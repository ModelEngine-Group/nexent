# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run the candidate Nginx image with a case-owned Gateway and controlled HTTP services."""

from contextlib import contextmanager
import os
import socket
import subprocess
import sys
import threading
import time

import httpx
import uvicorn

from shared.asset_registry import AssetDependencyError


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True, timeout=45).stdout.strip()


@contextmanager
def serve(app, bind="127.0.0.1", port=0):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((bind, port))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Case-owned HTTP server failed its startup check")
                time.sleep(0.05)
            yield sock.getsockname()[1]
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def docker_host():
    # A native Linux Docker daemon can reach its bridge address; desktop VMs provide host DNS.
    bind_address, container_host = "127.0.0.1", "host.docker.internal"
    if sys.platform.startswith("linux") and "Docker Desktop" not in docker("info", "--format", "{{.OperatingSystem}}"):
        bind_address = container_host = docker("network", "inspect", "bridge", "--format",
                                              "{{(index .IPAM.Config 0).Gateway}}")
    return bind_address, container_host


@contextmanager
def candidate_web(case_id, tmp_path, container_host, gateway_port, prefix):
    image = os.environ.get("NEXENT_STATIC_WEB_IMAGE", "nexent/nexent-web:latest")
    try:
        image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AssetDependencyError("image", "NEXENT_STATIC_WEB_IMAGE", case_id,
                                   detail="Build the candidate Web image on the local Docker daemon.") from exc
    # Forward the fixed Gateway port on container loopback to the case-owned HTTP server.
    relay = tmp_path / "test-gateway.conf"
    relay.write_text(
        "server {\n"
        "    listen 127.0.0.1:5013;\n"
        "    access_log off;\n"
        "    location / {\n"
        "        proxy_set_header Host $http_host;\n"
        f"        proxy_pass http://{container_host}:{gateway_port};\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    container = docker("create", "--publish", "127.0.0.1::3000", "--env", "NEXENT_HTTPS_MODE=disabled",
                       "--env", f"NEXT_PUBLIC_BASE_PATH={prefix}",
                       "--add-host", "nexent-gateway:127.0.0.1", "--add-host", "nexent-minio:127.0.0.1",
                       "--volume", f"{relay}:/etc/nginx/conf.d/test-gateway.conf:ro", image_id)
    try:
        docker("start", container)
        address = docker("port", container, "3000/tcp")
        assert address.startswith("127.0.0.1:")
        with httpx.Client(base_url=f"http://{address}{prefix}/", trust_env=False, timeout=15) as client:
            deadline = time.monotonic() + 20
            while True:
                try:
                    response = client.get("api/frontend-config")
                    if response.is_success and response.headers.get("content-type", "").startswith("application/json"):
                        break
                except httpx.TransportError:
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError("Candidate Web image did not serve its public configuration")
                time.sleep(0.1)
            yield client, container
    finally:
        docker("rm", "-f", container)
        assert not docker("ps", "-aq", "--filter", f"id={container}")
