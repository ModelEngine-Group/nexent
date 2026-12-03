# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project branding through the candidate Nginx image and signed Gateway HTTP calls."""

from contextlib import contextmanager
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time

import httpx
import jwt
import pytest
import uvicorn

from shared.asset_registry import AssetDependencyError
from shared.config import repo_root

CASE = "API-AUTO-FB865AC656B0B645"
BRANDING = "api/web_branding/assets/"
pytestmark = [pytest.mark.case_id(CASE), pytest.mark.stage("D2")]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True, timeout=45).stdout.strip()


@contextmanager
def serve(app, bind="127.0.0.1"):
    with socket.socket() as sock:
        sock.bind((bind, 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Branding fixture HTTP server failed its startup check")
                time.sleep(0.05)
            yield sock.getsockname()[1]
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


@pytest.fixture
def web(monkeypatch, tmp_path):
    from backend.http.server.app_factory import create_app
    from contracts.constants import environment
    from gateway.application import create_gateway_app
    from gateway.configuration import GatewaySettings
    from management.api.configuration import web_branding
    from management.services.configuration.web_branding import BrandingStore

    image = os.environ.get("NEXENT_STATIC_WEB_IMAGE", "nexent/nexent-web:latest")
    try:
        image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AssetDependencyError("image", "NEXENT_STATIC_WEB_IMAGE", CASE,
                                   detail="Build the candidate Web image on the local Docker daemon.") from exc
    # A native Linux Docker daemon can reach its bridge address; desktop VMs provide host DNS.
    bind_address, container_host = "127.0.0.1", "host.docker.internal"
    if sys.platform.startswith("linux") and "Docker Desktop" not in docker("info", "--format", "{{.OperatingSystem}}"):
        bind_address = container_host = docker("network", "inspect", "bridge", "--format",
                                              "{{(index .IPAM.Config 0).Gateway}}")
    prefix = os.environ.get("NEXENT_STATIC_WEB_BASE_PATH", "").rstrip("/")
    secret = secrets.token_hex(32)
    monkeypatch.setattr(environment, "GATEWAY_AUTH_ENABLED", True)
    monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", secret)
    monkeypatch.setattr(environment, "JWT_SECRET", secret)
    store = BrandingStore(tmp_path, repo_root() / "frontend/public", 10)
    app = create_app(enable_monitoring=False, gateway_identity_audience="management")
    app.include_router(web_branding.router)
    app.dependency_overrides[web_branding.configured_store] = lambda: store

    async def identity_lookup(query):
        # This Case controls only the identity repository; Gateway verifies actual session JWTs.
        user = query["user_id"]
        assert user in ("editor", "reader")
        return {"user_id": user, "tenant_id": "test-tenant", "kind": "session",
                "role": "SU" if user == "editor" else "USER"}

    def credential(user):
        now = int(time.time())
        return jwt.encode({"sub": user, "iss": "nexent", "aud": "authenticated",
                           "iat": now, "exp": now + 300, "ver": 1}, secret, algorithm="HS256")

    with serve(app) as management_port:
        settings = GatewaySettings(jwt_secret=secret, signing_secret=secret, auth_cookie_secure=False,
                                   management_url=f"http://127.0.0.1:{management_port}", web_base_path=prefix)
        edge = create_gateway_app(settings=settings, identity_lookup=identity_lookup)
        with serve(edge, bind_address) as gateway_port:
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
                            if client.get(BRANDING + "locales/zh/custom.json").headers.get("etag", "").strip('"') == store._current():
                                break
                        except httpx.TransportError:
                            pass
                        if time.monotonic() >= deadline:
                            raise RuntimeError("Candidate Web image did not serve the isolated Management version")
                        time.sleep(0.1)
                    yield client, store, credential, container
            finally:
                docker("rm", "-f", container)


def test_super_admin_project_config_asset_persistence(web):
    client, store, credential, container = web
    before = client.get(BRANDING + "locales/zh/custom.json")
    token = credential("editor")
    old = before.headers["etag"]
    data = {"configZh": '{"pageSubtitle":"发布样本"}', "configEn": '{"pageSubtitle":"Published sample"}'}
    files = {"logo": ("first.png", PNG, "image/png"), "logo2": ("second.png", PNG, "image/png")}
    for cookies in ({}, {"nexent_access_token": credential("reader")}):
        rejected = client.post("api/config/project-config", data=data, files=files, cookies=cookies)
        assert rejected.status_code == 403
        assert rejected.json() == {"message": "Super admin access required"}
        assert client.get("locales/zh/custom.json").headers["etag"] == old
    client.cookies.set("nexent_access_token", token)
    saved = client.post("api/config/project-config", headers={"If-Match": old}, data=data, files=files)
    assert saved.status_code == 200 and saved.json() == {"message": "success update"}
    revision = saved.headers["etag"].strip('"')
    assert old != saved.headers["etag"]
    assert store.pointer.read_text() == revision
    documents = []
    for lang, subtitle in (("zh", "发布样本"), ("en", "Published sample")):
        asset_path = f"locales/{lang}/custom.json"
        asset = client.get(BRANDING + asset_path, params={"rev": revision})
        assert asset.status_code == 200 and asset.headers["content-type"] == "application/json; charset=utf-8"
        assert asset.headers["etag"] == saved.headers["etag"] and asset.headers["cache-control"] == "no-store"
        assert asset.json()["productName"] == "Nexent" and asset.json()["pageSubtitle"] == subtitle
        legacy = client.get(asset_path, params={"rev": revision})
        assert legacy.status_code == 200 and legacy.content == asset.content and legacy.headers["etag"] == asset.headers["etag"]
        documents.append(asset)
    for name in ("modelengine-logo.png", "modelengine-logo2.png"):
        logo = client.get(BRANDING + name)
        assert logo.status_code == 200 and logo.content == PNG
        assert logo.headers["content-type"] == "image/png" and logo.headers["cache-control"] == "no-store"
        head = client.head(BRANDING + name)
        assert head.status_code == 200 and head.content == b"" and head.headers["cache-control"] == "no-store"
        assert client.head(name).headers["etag"] == head.headers["etag"]
        assert client.post(BRANDING + name).status_code == 405
    assert client.get(BRANDING + "missing.png").status_code == 404
    conflict = client.post("api/config/project-config", data=data, headers={"If-Match": old})
    assert conflict.status_code == 412
    # Only this fixture's temporary revision is ever modified for fault injection.
    owned_locale = store.versions / revision / "locales/zh/custom.json"
    owned_locale.unlink()
    fallback = client.get("locales/zh/custom.json")
    assert fallback.status_code == 200 and fallback.headers["cache-control"] == "no-store"
    assert fallback.json()["pageSubtitle"] == before.json()["pageSubtitle"]
    owned_locale.write_text("{invalid json")
    recovered = client.post("api/config/project-config", data=data)
    assert recovered.status_code == 200
    restored = client.get("locales/zh/custom.json")
    assert restored.status_code == 200 and restored.json() == {}
    assert token not in "".join(r.text for r in [saved, rejected, *documents, fallback, recovered, restored])
    logs = subprocess.run(["docker", "logs", container], capture_output=True, check=True)
    assert token.encode() not in logs.stdout + logs.stderr
