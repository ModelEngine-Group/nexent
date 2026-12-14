# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the static Web image and install both Compose variants and a real Helm release."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

import httpx
import pytest
import yaml

from shared.asset_registry import AssetDependencyError
from shared.case_evidence import write_case_evidence
from shared.config import test_root
from shared.web_static_deployment import deployment_trial, eventually, tls_context

CASE_ID = "DEPLOY-WEB-STATIC-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.p0, pytest.mark.deploy]
LOG_TIMESTAMP = re.compile(r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}")


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=60).stdout


def certificate(path, name):
    base = path / name
    base.mkdir()
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
        "-keyout", str(base / "server.key"), "-out", str(base / "server.pem"))
    return base


def server_fingerprint(host, port):
    with socket.create_connection((host, port), timeout=3) as sock:
        with tls_context().wrap_socket(sock, server_hostname=host) as secure:
            return hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest()


def assert_redacted_access_paths(client, origin, identifier):
    samples = {
        "/zh/share/private-share-value": "/zh/share/{shareId}",
        "/share/private-share-value/extra": "/share/{shareId}/extra",
        "/en/%73hare/private-encoded-share-value": "/en/share/{shareId}",
        "/api/share/private-api-share-value/assets/smoke%20asset/download": "/api/share/{share_token}/assets/smoke%20asset/download",
        "/api/share/conversation/123": "/api/share/conversation/123",
        "/api/invitations/private-invitation-value/check": "/api/invitations/{invitation_code}/check",
        "/api/invitations/list": "/api/invitations/list",
        "/api/conversation/123/": "/api/conversation/123/",
        "/api/conversation/list": "/api/conversation/list",
        "/api/user/tokens/123": "/api/user/tokens/123",
        "/nb/a2a/smoke-endpoint/.well-known/agent-card.json": "/nb/a2a/smoke-endpoint/.well-known/agent-card.json",
        "/nb/a2a/smoke-endpoint/tasks/smoke-task": "/nb/a2a/smoke-endpoint/tasks/smoke-task",
        "/nexent/attachments/smoke%2Freport.txt": "/nexent/attachments/smoke%2Freport.txt",
        "/assets/missing-build-file.js": "/assets/missing-build-file.js",
        "/unlisted-page/test%20name/": "/unlisted-page/test%20name/",
        "/agents": "/agents",
    }
    headers = {"Cookie": "session=private-cookie-value", "Authorization": "Bearer private-auth-value"}
    failures = set()
    for path, template in samples.items():
        response = client.get(origin + path, params={"signature": "private-query-value"}, headers=headers)
        if response.is_error:
            failures.add((template, str(response.status_code)))
    remove_invite = client.delete(origin + "/api/invitations/list", headers=headers)
    assert remove_invite.status_code == 502
    removed_path = ["/api/invitations/{invitation_code}", "DELETE", "502"]

    cached_paths = {"/favicon.png", "/locales/en/common.json"}
    for path in sorted(cached_paths):
        url = origin + path
        first = client.get(url)
        assert first.status_code == 200 and first.headers["etag"]
        cached = client.get(url, params={"signature": "private-query-value"},
                            headers={**headers, "If-None-Match": first.headers["etag"]})
        assert cached.status_code == 304

    for logs in (
        run("docker", "exec", identifier, "cat", "/mnt/nexent-data/logs/web/nexent_web.log"),
        run("docker", "logs", identifier),
    ):
        expected = set(samples.values()) | cached_paths | {"/zh/newchat", "/healthz"}
        entries = [line.split() for line in logs.splitlines()]
        entries = [entry for entry in entries if len(entry) >= 3 and entry[2] in expected]
        assert all(len(entry) == 7 and LOG_TIMESTAMP.fullmatch(" ".join(entry[:2])) for entry in entries)
        assert {entry[2] for entry in entries if entry[3] == "GET"} == expected
        assert {entry[2] for entry in entries if entry[3:5] == ["GET", "304"]} == cached_paths
        assert any(line.split()[2:5] == removed_path for line in logs.splitlines())
        assert "private-" not in logs

    assert {
        ("/assets/missing-build-file.js", "404"),
        ("/unlisted-page/test%20name/", "404"),
        ("/api/conversation/123/", "502"),
    } <= failures
    errors = run("docker", "exec", identifier, "cat", "/mnt/nexent-data/logs/web/nexent_web_error.log")
    http_entries = [line.split() for line in errors.splitlines()]
    http_entries = [entry for entry in http_entries if len(entry) >= 3 and entry[2].startswith("/")]
    assert all(len(entry) == 7 and LOG_TIMESTAMP.fullmatch(" ".join(entry[:2])) for entry in http_entries)
    assert all(400 <= int(entry[4]) <= 599 for entry in http_entries)
    assert failures <= {(entry[2], entry[4]) for entry in http_entries if entry[3] == "GET"}
    assert any(entry[2:5] == removed_path for entry in http_entries)
    assert all("private-" not in " ".join(entry) for entry in http_entries)


@pytest.mark.parametrize("mode", ["disabled", "self-signed", "custom", "missing", "invalid", "mismatch"])
@pytest.mark.parametrize("prefix", ["", "/team_1/web-v2~x"], ids=["root", "subpath"])
def test_candidate_image_listener_and_certificate(tmp_path, mode, prefix):
    """Use an ephemeral host mapping here. The rollout test checks each deployment's public port."""
    image = os.environ.get("NEXENT_WEB_D5_IMAGE", "").strip()
    if not image or not shutil.which("docker"):
        raise AssetDependencyError("deployment", "web_static_image", CASE_ID, detail="Set NEXENT_WEB_D5_IMAGE to the loaded candidate Web image")
    image_id = run("docker", "image", "inspect", image, "--format", "{{.Id}}").strip()
    name = "nexent-d5-web-" + uuid4().hex
    args = ["docker", "create", "--name", name, "--label", "nexent.d5=" + name,
            "-p", "127.0.0.1::3000", "--add-host", "nexent-gateway:127.0.0.1",
            "--add-host", "nexent-minio:127.0.0.1"]
    expected = None
    if mode != "disabled":
        files = certificate(tmp_path, "cert")
        expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert((files / "server.pem").read_text())).hexdigest()
        if mode == "invalid":
            (files / "server.pem").write_text("invalid certificate")
        elif mode == "mismatch":
            shutil.copyfile(certificate(tmp_path, "other") / "server.key", files / "server.key")
        elif mode == "missing":
            (files / "server.pem").unlink()
        args.extend(["-v", f"{files}:/etc/nginx/ssl:ro"])
    actual_mode = mode if mode in {"disabled", "self-signed", "custom"} else "custom"
    args.extend(["-e", "NEXENT_HTTPS_MODE=" + actual_mode, "-e", "NEXT_PUBLIC_BASE_PATH=" + prefix, image_id])
    identifier = run(*args).strip()
    try:
        run("docker", "start", identifier)
        if mode in {"missing", "invalid", "mismatch"}:
            assert int(run("docker", "wait", identifier).strip()) != 0
            assert run("docker", "inspect", "-f", "{{.State.Running}}", identifier).strip() == "false"
            repaired = certificate(tmp_path, "repaired")
            for name_part in ("server.pem", "server.key"):
                shutil.copyfile(repaired / name_part, files / name_part)
            expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert((files / "server.pem").read_text())).hexdigest()
            run("docker", "start", identifier)
        mapping = run("docker", "port", identifier, "3000/tcp").strip()
        host, port = mapping.rsplit(":", 1)
        assert host == "127.0.0.1"
        scheme = "http" if mode == "disabled" else "https"
        with httpx.Client(verify=False, trust_env=False, timeout=1) as client:
            deadline = time.monotonic() + 30
            while True:
                try:
                    good = client.get(f"{scheme}://{mapping}{prefix}/zh/newchat")
                    if good.status_code == 200 and "text/html" in good.headers.get("content-type", ""):
                        break
                except httpx.RequestError:
                    pass
                assert time.monotonic() < deadline, "The selected protocol did not serve the page"
                time.sleep(0.2)
            assert f'<base data-nexent-base href="{prefix}/"' in good.text
            if prefix:
                assert client.get(f"{scheme}://{mapping}/zh/newchat").status_code == 404
                assert client.get(f"{scheme}://{mapping}/en/share/private-outside-prefix").status_code == 404
            other = "https" if mode == "disabled" else "http"
            try:
                wrong = client.get(f"{other}://{mapping}{prefix}/zh/newchat")
            except httpx.RequestError:
                pass
            else:
                assert wrong.status_code >= 400
            assert client.get(f"{scheme}://{mapping}/healthz").is_success
            assert_redacted_access_paths(client, f"{scheme}://{mapping}{prefix}", identifier)
            if prefix:
                logs = run("docker", "logs", identifier)
                assert " /en/share/{shareId} GET 404 " in logs
        ipv6_health = ["docker", "exec", identifier, "curl", "-kfSs", "--noproxy", "*", "--max-time", "3"]
        version = run("docker", "exec", identifier, "cat", "/etc/nexent-web/version")
        assert run(*ipv6_health, f"{scheme}://[::1]:3000/healthz") == version
        wrong_ipv6 = subprocess.run([*ipv6_health, f"{other}://[::1]:3000/healthz"],
                                    capture_output=True, text=True, timeout=10)
        assert wrong_ipv6.returncode != 0
        if expected:
            assert server_fingerprint(host, int(port)) == expected
        interpreters = run("docker", "exec", identifier, "sh", "-c",
                           'for binary in node nodejs python python3; do command -v "$binary" || :; done')
        assert not interpreters.strip(), f"Unexpected runtime in the Web image: {interpreters.strip()}"
        assert run("docker", "exec", identifier, "cat", "/proc/1/comm").strip() == "nginx"
        assert run("docker", "exec", identifier, "pidof", "crond").strip()
        run("docker", "exec", identifier, "test", "-s", "/mnt/nexent-data/logs/web/nexent_web.log")
    finally:
        run("docker", "rm", "-f", identifier)
        assert not run("docker", "ps", "-aq", "--filter", "label=nexent.d5=" + name).strip()
    profile = "subpath" if prefix else "root"
    write_case_evidence(f"web-image-{profile}-{mode}", {
        "mode": mode, "prefix": prefix, "image_id": image_id, "cleanup_verified": True,
    })


@pytest.mark.parametrize("mode", ["disabled", "custom"], ids=["http", "https"])
def test_candidate_image_persists_error_log(tmp_path, mode):
    image = os.environ.get("NEXENT_WEB_D5_IMAGE", "").strip()
    if not image or not shutil.which("docker"):
        raise AssetDependencyError("deployment", "web_static_image", CASE_ID, detail="Set NEXENT_WEB_D5_IMAGE to the loaded candidate Web image")
    image_id = run("docker", "image", "inspect", image, "--format", "{{.Id}}").strip()
    case_label = "nexent.d5=web-error-" + uuid4().hex
    containers = []
    scheme = "http" if mode == "disabled" else "https"
    log_dir = "/mnt/nexent-data/logs/web"
    marker = f'write() to "{log_dir}/nexent_web.log" failed'

    with TemporaryDirectory(dir=tmp_path) as directory:
        work = Path(directory)
        logs = work / "logs" / "web"
        logs.mkdir(parents=True)
        access_log = logs / "nexent_web.log"
        error_log = logs / "nexent_web_error.log"
        archive = logs / "nexent_web_error.log.1"
        state = logs / ".logrotate_error.status"
        # Fail only access log writes, without consuming disk space.
        access_log.symlink_to("/dev/full")
        args = ["docker", "run", "-d", "--network", "none", "--label", case_label,
                "--add-host", "nexent-gateway:127.0.0.1", "--add-host", "nexent-minio:127.0.0.1",
                "-v", f"{logs.parent}:/mnt/nexent-data/logs",
                "-e", "NEXENT_HTTPS_MODE=" + mode, "-e", "LOG_MAX_BYTES=1"]
        if mode == "custom":
            args += ["-v", f"{certificate(work, 'cert')}:/etc/nginx/ssl:ro"]

        def start_web():
            identifier = run(*args, image_id).strip()
            containers.append(identifier)
            # Run rotation explicitly at the assertion point.
            started = subprocess.run(
                ["docker", "exec", identifier, "sh", "-ec",
                 'for i in $(seq 1 50); do '
                 'if [ -s /run/nginx.pid ]; then kill -STOP "$(pidof crond)"; exit 0; fi; '
                 'sleep 0.1; done; exit 1'],
                capture_output=True, text=True, timeout=10,
            )
            if started.returncode:
                console = subprocess.run(["docker", "logs", "--tail", "15", identifier],
                                         check=True, capture_output=True, text=True, timeout=10)
                pytest.fail(started.stderr + console.stdout + console.stderr)
            return identifier

        def request_health(identifier):
            return run("docker", "exec", identifier, "curl", "-kfSs", "--retry", "3", "--retry-connrefused",
                       f"{scheme}://127.0.0.1:3000/healthz")

        def emit_error(identifier):
            request_health(identifier)
            content = error_log.read_text() if error_log.is_file() else ""
            return content if marker in content else ""

        try:
            original = start_web()
            before = eventually(lambda: emit_error(original), seconds=5)
            console = subprocess.run(["docker", "logs", original], check=True, capture_output=True, text=True, timeout=10)
            assert marker in console.stderr
            run("docker", "exec", original, "nexent-web-logrotate", "3", log_dir, "_error")
            eventually(lambda: archive.is_file() and error_log.is_file(), seconds=5)
            assert before == archive.read_text()
            assert state.is_file()
            assert not (logs / ".logrotate.status").exists()
            assert access_log.is_symlink()
            assert not (logs / "nexent_web.log.1").exists()

            current = eventually(lambda: emit_error(original), seconds=5)
            saved_state = state.read_bytes()
            run("docker", "exec", original, "sh", "-ec", 'rm "$1"; : > "$1"',
                "restore-access-log", log_dir + "/nexent_web.log")
            run("docker", "rm", "-f", original)
            containers.remove(original)

            replacement = start_web()
            assert replacement != original
            request_health(replacement)
            eventually(lambda: access_log.is_file() and "GET 200 " in access_log.read_text(), seconds=5)
            assert error_log.read_text().startswith(current)
            assert before == archive.read_text()
            assert saved_state == state.read_bytes()
        finally:
            for identifier in containers:
                run("docker", "rm", "-f", identifier)
            assert not run("docker", "ps", "-aq", "--filter", "label=" + case_label).strip()
    assert not work.exists()
    write_case_evidence(f"web-error-log-{scheme}", {
        "mode": mode, "image_id": image_id, "error_rotated": True, "persisted_across_replacement": True,
        "cleanup_verified": True,
    })


@pytest.mark.parametrize("prefix", ["", "/team/web"], ids=["root", "subpath"])
def test_candidate_image_custom_routes(tmp_path, prefix):
    image = os.environ.get("NEXENT_WEB_D5_IMAGE", "").strip()
    if not image or not shutil.which("docker"):
        raise AssetDependencyError("deployment", "web_static_image", CASE_ID,
                                   detail="Set NEXENT_WEB_D5_IMAGE to the loaded candidate Web image")
    image_id = run("docker", "image", "inspect", image, "--format", "{{.Id}}").strip()
    network_name = "nexent-d5-routes-" + uuid4().hex
    label = "nexent.d5=" + network_name
    fixture = tmp_path / "upstream.conf"
    fixture.write_text('events {}\nhttp { server { listen 8080;\n'
                       'location / { return 200 "$request_uri|$http_cookie|$http_authorization"; }\n'
                       '} }\n')
    routes = tmp_path / "routes.d"
    routes.mkdir()
    fragment = routes / "reports.conf"

    network = run("docker", "network", "create", "--label", label, network_name).strip()
    containers = []
    try:
        containers.append(run("docker", "run", "-d", "--network", network, "--network-alias", "reports",
                              "--label", label, "-v", f"{fixture}:/tmp/upstream.conf:ro", "--entrypoint", "nginx",
                              image_id, "-c", "/tmp/upstream.conf", "-g", "daemon off;").strip())
        web = run("docker", "run", "-d", "--network", network, "--label", label, "-p", "127.0.0.1::3000",
                  "--add-host", "nexent-gateway:127.0.0.1", "--add-host", "nexent-minio:127.0.0.1",
                  "-e", "NEXT_PUBLIC_BASE_PATH=" + prefix, "-v", f"{routes}:/etc/nexent-web/routes.d:ro",
                  image_id).strip()
        containers.append(web)
        origin = "http://" + run("docker", "port", web, "3000/tcp").strip()
        route_url = origin + prefix + "/reports/summary?year=2026"
        overlapping_url = origin + prefix + "/api/conversation/list"
        headers = {"Cookie": "session=fixture-cookie", "Authorization": "Bearer fixture-authorization"}

        def reload_nginx():
            return subprocess.run(["docker", "exec", web, "sh", "-c", "nginx -t && nginx -s reload"],
                                  capture_output=True, text=True, timeout=10)

        with httpx.Client(trust_env=False, timeout=1) as client:
            def ready():
                try:
                    return client.get(origin + "/healthz").status_code == 200
                except httpx.RequestError:
                    return False

            eventually(ready, seconds=10)
            page = client.get(origin + prefix + "/zh/newchat")
            assert page.status_code == 200 and "text/html" in page.headers["content-type"]
            assert client.get(origin + prefix + "/api/frontend-config").status_code == 200
            assert client.get(overlapping_url).status_code == 502
            assert client.get(route_url).status_code == 404

            fragment.write_text('location /reports/ {\n'
                                '    proxy_pass http://reports:8080/;\n'
                                '    proxy_set_header Host $proxy_host;\n'
                                '    proxy_set_header Cookie "";\n'
                                '    proxy_set_header Authorization "";\n'
                                '}\n'
                                'location = /api/conversation/list { return 204; }\n')
            reloaded = reload_nginx()
            assert reloaded.returncode == 0, reloaded.stderr
            eventually(lambda: client.get(overlapping_url).status_code == 204, seconds=5)
            routed = client.get(route_url, headers=headers)
            assert routed.status_code == 200 and routed.text == "/summary?year=2026||"
            if prefix:
                assert client.get(origin + "/reports/summary").status_code == 404

            fragment.write_text('location /reports/ { proxy_pass http://reports:8080/v2/; }\n')
            reloaded = reload_nginx()
            assert reloaded.returncode == 0, reloaded.stderr
            eventually(lambda: client.get(route_url).text == "/v2/summary?year=2026||", seconds=5)
            assert client.get(overlapping_url).status_code == 502

            (routes / "duplicate.conf").write_text('location /reports/ { return 500; }\n')
            failed = reload_nginx()
            assert failed.returncode != 0 and "duplicate location" in failed.stderr
            assert client.get(route_url).text == "/v2/summary?year=2026||"
            assert client.get(origin + "/healthz").status_code == 200
    finally:
        if containers:
            run("docker", "rm", "-f", *containers)
        run("docker", "network", "rm", network)
        assert not run("docker", "ps", "-aq", "--filter", "label=" + label).strip()
        assert not run("docker", "network", "ls", "-q", "--filter", "label=" + label).strip()
    write_case_evidence(f"web-custom-routes-{'subpath' if prefix else 'root'}", {
        "image_id": image_id, "prefix": prefix, "reload_verified": True, "cleanup_verified": True,
    })


def test_candidate_image_persists_crond_log(tmp_path):
    image = os.environ.get("NEXENT_WEB_D5_IMAGE", "").strip()
    if not image or not shutil.which("docker"):
        raise AssetDependencyError("deployment", "web_static_image", CASE_ID, detail="Set NEXENT_WEB_D5_IMAGE to the loaded candidate Web image")
    image_id = run("docker", "image", "inspect", image, "--format", "{{.Id}}").strip()
    case_label = "nexent.d5=web-crond-" + uuid4().hex
    containers = []
    log_dir = "/mnt/nexent-data/logs/web"
    startup = "crond: crond (busybox"
    task_error = "cannot stat /run/nexent-web/logrotate.conf"

    with TemporaryDirectory(dir=tmp_path) as directory:
        logs = Path(directory) / "web"
        logs.mkdir()
        current = logs / "nexent_web_crond.log"
        archive = logs / "nexent_web_crond.log.1"
        args = ["docker", "run", "-d", "--network", "none", "--label", case_label,
                "--add-host", "nexent-gateway:127.0.0.1", "--add-host", "nexent-minio:127.0.0.1",
                "-v", f"{directory}:/mnt/nexent-data/logs", image_id]

        def start_web():
            identifier = run(*args).strip()
            containers.append(identifier)
            return identifier

        def log_contains(marker):
            return current.is_file() and marker in current.read_text()

        try:
            original = start_web()
            eventually(lambda: log_contains(startup), seconds=5)
            run("docker", "exec", original, "logrotate", "--force", "--wait-for-state-lock",
                "--state", f"{log_dir}/.logrotate_crond.status", "/run/nexent-web/logrotate_crond.conf")
            archived = archive.read_text()
            assert startup in archived
            assert (logs / ".logrotate_crond.status").is_file()
            assert not (logs / "nexent_web.log.1").exists()
            assert not (logs / "nexent_web_error.log.1").exists()
            run("docker", "exec", original, "rm", "/run/nexent-web/logrotate.conf")
            eventually(lambda: log_contains(task_error), seconds=65)
            before = current.read_text()
            assert any(line.startswith("crond:") and "nexent-web-logrotate" in line for line in before.splitlines())
            console = subprocess.run(["docker", "logs", original], check=True, capture_output=True, text=True, timeout=10)
            for stream in (console.stdout, console.stderr):
                assert "crond:" not in stream and task_error not in stream

            run("docker", "rm", "-f", original)
            containers.remove(original)
            assert start_web() != original
            eventually(lambda: log_contains(startup), seconds=5)
            assert current.read_text().startswith(before)
            assert archive.read_text() == archived
        finally:
            for identifier in containers:
                run("docker", "rm", "-f", identifier)
            assert not run("docker", "ps", "-aq", "--filter", "label=" + case_label).strip()
    assert not Path(directory).exists()
    write_case_evidence("web-crond-log", {
        "image_id": image_id, "crond_rotated": True, "persisted_across_replacement": True,
        "console_excluded": True, "cleanup_verified": True,
    })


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


def test_candidate_image_replica_log_mounts(tmp_path):
    """Use the rendered Helm mounts with two independent Nginx processes on a test-owned volume."""
    image = os.environ.get("NEXENT_WEB_D5_IMAGE", "").strip()
    if not image or not shutil.which("docker") or not shutil.which("helm"):
        raise AssetDependencyError("deployment", "web_static_image", CASE_ID,
                                   detail="Provide Helm, Docker and the loaded candidate NEXENT_WEB_D5_IMAGE")
    image_id = run("docker", "image", "inspect", image, "--format", "{{.Id}}").strip()
    chart = Path(__file__).resolve().parents[3] / "deploy/k8s/helm/nexent"
    manifest = run("helm", "template", "web-test", chart, "--set", "nexent-web.replicaCount=2",
                   "--set", "nexent-common.secrets.jwtSecret=test-fixture", "--show-only",
                   "charts/nexent-web/templates/deployment.yaml")
    spec = yaml.safe_load(manifest)["spec"]
    web = next(item for item in spec["template"]["spec"]["containers"] if item["name"] == "nexent-web")
    uid_field = next(item for item in web["env"] if item["name"] == "POD_UID")
    assert uid_field["valueFrom"]["fieldRef"]["fieldPath"] == "metadata.uid"
    assert spec["replicas"] == 2
    label = "nexent.d5=web-replicas-" + uuid4().hex
    pods = {}

    def execute(pod, *args):
        return run("docker", "exec", pod, *args)

    def start(volume):
        uid = str(uuid4())
        args = ["docker", "create", "--network", "none", "--label", label, "-e", "POD_UID=" + uid,
                "--add-host", "nexent-gateway:127.0.0.1", "--add-host", "nexent-minio:127.0.0.1"]
        for mount in web["volumeMounts"]:
            if mount["name"] == "nexent-logs":
                path = mount.get("subPathExpr", mount.get("subPath", "")).replace("$(POD_UID)", uid)
                source = (volume / path).resolve()
                assert source.is_relative_to(volume)
                source.mkdir(parents=True, exist_ok=True)
                args.extend(["-v", f"{source}:{mount['mountPath']}" + (":ro" if mount.get("readOnly") else "")])
        pod = run(*args, image_id).strip()
        pods[pod] = uid
        run("docker", "start", pod)
        execute(pod, "curl", "-fsS", "--retry", "5", "--retry-connrefused", "http://127.0.0.1:3000/healthz")
        return pod

    with TemporaryDirectory(dir=tmp_path) as directory:
        volume = Path(directory).resolve()
        (volume / "web").mkdir()
        legacy = volume / "web/nexent_web.log"
        legacy.write_text("previous flat Web log\n")
        try:
            first, second = start(volume), start(volume)
            assert_independent_web_logs(pods, execute)
            archive = "/mnt/nexent-data/logs/web-history/" + pods[first] + "/nexent_web.log.1"
            recorded = execute(second, "cat", archive)
            run("docker", "rm", "-f", first, second)
            pods.clear()
            replacement = start(volume)
            assert execute(replacement, "cat", archive) == recorded
            assert execute(replacement, "cat", "/mnt/nexent-data/logs/web-history/nexent_web.log") == "previous flat Web log\n"
        finally:
            if pods:
                run("docker", "rm", "-f", *pods)
            assert not run("docker", "ps", "-aq", "--filter", "label=" + label).strip()
    assert not volume.exists()
    write_case_evidence("web-replica-log-mounts", {"image_id": image_id, "concurrent_writers": 2,
                        "historical_archive_retained": True, "legacy_log_retained": True, "cleanup_verified": True})


@pytest.mark.parametrize("variant", ["development", "production", "helm"])
def test_offline_fresh_deployment(variant):
    profile_file = test_root() / "config/web-static-d5.yaml"
    if not profile_file.is_file():
        raise AssetDependencyError("deployment", "web_static_lab", CASE_ID,
                                   detail="Provide the dedicated offline lab described in this Case's lab.example.yaml")
    profile = yaml.safe_load(profile_file.read_text())
    deployment_trial(variant, profile, write_case_evidence, assert_independent_web_logs)
