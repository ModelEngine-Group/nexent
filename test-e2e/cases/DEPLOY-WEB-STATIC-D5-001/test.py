# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the static Web image and install both Compose variants and a real Helm release."""

import hashlib
import json
import os
from pathlib import Path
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
from shared.web_static_deployment import deployment_trial, eventually

CASE_ID = "DEPLOY-WEB-STATIC-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.p0, pytest.mark.deploy]


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=60).stdout


def certificate(path, name):
    base = path / name
    base.mkdir()
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
        "-keyout", str(base / "server.key"), "-out", str(base / "server.pem"))
    return base


def server_fingerprint(host, port):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=3) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as secure:
            return hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest()


@pytest.mark.parametrize("mode", ["disabled", "self-signed", "custom", "missing", "invalid", "mismatch"])
@pytest.mark.parametrize("prefix", ["", "/team_1/web-v2~x"], ids=["root", "subpath"])
def test_candidate_image_listener_and_certificate(tmp_path, mode, prefix):
    """Use an ephemeral host mapping here; the full rollout test checks the published 3000."""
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
            other = "https" if mode == "disabled" else "http"
            try:
                wrong = client.get(f"{other}://{mapping}{prefix}/zh/newchat")
            except httpx.RequestError:
                pass
            else:
                assert wrong.status_code >= 400
            assert client.get(f"{scheme}://{mapping}/healthz").is_success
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


@pytest.mark.parametrize("variant", ["development", "production", "helm"])
def test_offline_fresh_deployment(variant):
    profile_file = test_root() / "config/web-static-d5.yaml"
    if not profile_file.is_file():
        raise AssetDependencyError("deployment", "web_static_lab", CASE_ID,
                                   detail="Provide the dedicated offline lab described in this Case's lab.example.yaml")
    profile = yaml.safe_load(profile_file.read_text())
    deployment_trial(variant, profile, write_case_evidence)
