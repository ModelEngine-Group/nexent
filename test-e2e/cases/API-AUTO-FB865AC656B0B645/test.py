# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project branding through the candidate Nginx image and signed Gateway HTTP calls."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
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


@contextmanager
def running_web(monkeypatch, tmp_path):
    from backend.http.server.app_factory import create_app
    from contracts.constants import environment
    from gateway.application import create_gateway_app
    from gateway.configuration import GatewaySettings
    from management.api.configuration import web_branding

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
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", 10)
    app = create_app(enable_monitoring=False, gateway_identity_audience="management")
    app.include_router(web_branding.router)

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
                            ready = client.get(BRANDING + "locales/zh/custom.json")
                            if ready.status_code == 200 and ready.headers["content-type"].startswith("application/json"):
                                break
                        except httpx.TransportError:
                            pass
                        if time.monotonic() >= deadline:
                            raise RuntimeError("Candidate Web image did not serve the isolated Management configuration")
                        time.sleep(0.1)
                    yield client, credential, container
            finally:
                docker("rm", "-f", container)


@pytest.fixture
def project_dir(tmp_path):
    with TemporaryDirectory(dir=tmp_path) as directory:
        yield Path(directory)


@pytest.fixture
def web(monkeypatch, project_dir):
    with running_web(monkeypatch, project_dir) as services:
        yield services


ZH = "locales/zh/custom.json"
EN = "locales/en/custom.json"
SYSTEM = "modelengine-logo.png"
SECONDARY = "modelengine-logo2.png"
OPTIONAL = ("home-logo.png", "home-logo.jpg", "browser-tab-logo.png", "browser-tab-logo.jpg")
HOME_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlO8agAAAAASUVORK5CYII="
)


def public_asset(client, name):
    response = client.get(BRANDING + name)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    old_url = client.get(name)
    assert old_url.status_code == 200 and old_url.content == response.content
    head = client.head(BRANDING + name)
    assert head.status_code == 200 and head.content == b"" and head.headers["cache-control"] == "no-store"
    return response


def test_super_admin_project_config_asset_persistence(web, project_dir):
    client, credential, container = web
    defaults = repo_root() / "frontend/public"
    before = public_asset(client, ZH).json()
    assert before == json.loads((defaults / ZH).read_text(encoding="utf-8")) | {"FILE_UPLOAD_SIZE_LIMIT": 10}
    for name in (SYSTEM, SECONDARY, *OPTIONAL):
        packaged = defaults / (SYSTEM if name in OPTIONAL else name)
        assert public_asset(client, name).content == packaged.read_bytes()
        assert not (project_dir / name).exists()
    token = credential("editor")
    data = {"configZh": '{"pageSubtitle":"发布样本"}', "configEn": '{"pageSubtitle":"Published sample"}'}
    files = {"logo": ("first.png", HOME_PNG, "image/png"), "logo2": ("second.png", PNG, "image/png")}
    for cookies in ({}, {"nexent_access_token": credential("reader")}):
        rejected = client.post("api/config/project-config", data=data, files=files, cookies=cookies)
        assert rejected.status_code == 403
        assert rejected.json() == {"message": "Super admin access required"}
        assert public_asset(client, ZH).json() == before

    client.cookies.set("nexent_access_token", token)
    saved = client.post("api/config/project-config", data=data, files=files)
    assert saved.status_code == 200 and saved.json() == {"message": "success update"}
    for name, subtitle in ((ZH, "发布样本"), (EN, "Published sample")):
        asset = public_asset(client, name)
        assert asset.headers["content-type"].split(";")[0] == "application/json"
        assert asset.json()["productName"] == "Nexent" and asset.json()["pageSubtitle"] == subtitle
        assert asset.json() == json.loads((project_dir / name).read_text(encoding="utf-8"))
    for name, expected in ((SYSTEM, PNG), (SECONDARY, HOME_PNG)):
        logo = public_asset(client, name)
        assert logo.headers["content-type"] == "image/png"
        assert logo.content == (project_dir / name).read_bytes() == expected
        assert client.post(BRANDING + name).status_code == 405
    assert client.get(BRANDING + "test-gateway.conf").status_code == 404
    files_before = {name: (project_dir / name).read_bytes() for name in (ZH, EN, SYSTEM, SECONDARY)}
    invalid = {"logo2": ("replacement.png", HOME_PNG), "homeLogo": ("bad.png", b"invalid")}
    failed = client.post("api/config/project-config", data={"configZh": '{"productName":"invalid"}', "configEn": "{}"},
                         files=invalid)
    assert failed.status_code == 400
    assert {name: (project_dir / name).read_bytes() for name in files_before} == files_before

    # A destination that cannot be replaced must leave the remaining owned files intact.
    blocked = project_dir / SECONDARY
    blocked.unlink()
    blocked.mkdir()
    try:
        failed_store = client.post("api/config/project-config", data={"configZh": '{"productName":"failed"}', "configEn": "{}"},
                                   files=files)
        assert failed_store.status_code == 503
    finally:
        blocked.rmdir()
        blocked.write_bytes(files_before[SECONDARY])
    assert {name: (project_dir / name).read_bytes() for name in files_before} == files_before
    (project_dir / ZH).unlink()
    assert public_asset(client, ZH).json() == before
    (project_dir / ZH).write_text("{invalid json", encoding="utf-8")
    assert client.get(BRANDING + ZH).status_code == 503
    repair = {"homeTitle": "已修复", "productName": "修复名称", "pageSubtitle": "恢复副标题"}
    recovered = client.post("api/config/project-config", data={**data, "configZh": json.dumps(repair)})
    assert recovered.status_code == 200
    restored = public_asset(client, ZH)
    assert restored.json() == before | repair
    assert token not in "".join(r.text for r in [saved, rejected, failed, recovered, restored])
    logs = subprocess.run(["docker", "logs", container], capture_output=True, check=True)
    assert token.encode() not in logs.stdout + logs.stderr
    assert not (project_dir / ".web-branding").exists()


def test_fixed_brand_files_survive_restart_and_follow_volume_edits(monkeypatch, project_dir):
    defaults = repo_root() / "frontend/public"
    legacy = {"productName": "旧项目", "homeTitle": "", "homeLogo": "home-logo.png?v=ea0123456789",
              "customKey": "保留旧值", "FILE_UPLOAD_SIZE_LIMIT": 42}
    (project_dir / ZH).parent.mkdir(parents=True)
    (project_dir / ZH).write_text(json.dumps(legacy), encoding="utf-8")
    (project_dir / SYSTEM).write_bytes(PNG)
    (project_dir / "home-logo.png").write_bytes(HOME_PNG)
    # A volume used by the preview release may also contain abandoned snapshot files.
    preview = project_dir / ".web-branding"
    ignored = preview / "versions" / ("a" * 32) / ZH
    ignored.parent.mkdir(parents=True)
    ignored.write_text('{"productName":"obsolete"}', encoding="utf-8")
    (preview / "current").write_text("a" * 32)
    (ignored.parents[2] / "upload-limit").write_text("10")

    def verify_files(client, expected_zh, system):
        assert public_asset(client, ZH).json() == expected_zh | {"FILE_UPLOAD_SIZE_LIMIT": 10}
        assert public_asset(client, EN).json() == json.loads((defaults / EN).read_text()) | {"FILE_UPLOAD_SIZE_LIMIT": 10}
        assert public_asset(client, SYSTEM).content == system
        assert public_asset(client, SECONDARY).content == (defaults / SECONDARY).read_bytes()
        for name in OPTIONAL:
            expected = HOME_PNG if name == "home-logo.png" else system
            response = public_asset(client, name)
            assert response.content == expected and response.headers["content-type"] == "image/png"
        home = client.get(public_asset(client, ZH).json()["homeLogo"])
        assert home.status_code == 200 and home.content == HOME_PNG

    with running_web(monkeypatch, project_dir) as (client, credential, _):
        verify_files(client, legacy, PNG)
        assert not (project_dir / EN).exists() and not (project_dir / SECONDARY).exists()
        assert json.loads((project_dir / ZH).read_text()) == legacy
        client.cookies.set("nexent_access_token", credential("editor"))
        post = client.post("api/config/project-config", data={"configZh": '{"productName":"新名称"}', "configEn": "{}"})
        assert post.status_code == 200
    saved = legacy | {"productName": "新名称"}
    with running_web(monkeypatch, project_dir) as (client, _, _):
        verify_files(client, saved, PNG)
        edited = saved | {"productName": "卷内修改"}
        (project_dir / ZH).write_text(json.dumps(edited), encoding="utf-8")
        (project_dir / SYSTEM).write_bytes(HOME_PNG)
        verify_files(client, edited, HOME_PNG)
    assert ignored.read_text() == '{"productName":"obsolete"}'
    assert (preview / "current").read_text() == "a" * 32
    assert list((preview / "versions").iterdir()) == [ignored.parents[2]]


def test_concurrent_project_edits_preserve_independent_fields(web, project_dir):
    client, credential, _ = web
    client.cookies.set("nexent_access_token", credential("editor"))
    start = threading.Barrier(2)

    def save(fields):
        start.wait(timeout=5)
        return client.post("api/config/project-config", data={"configZh": json.dumps(fields), "configEn": "{}"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save, ({"homeTitle": "系统首页"}, {"productName": "并发保存"})))
    assert [response.status_code for response in responses] == [200, 200]
    visible = public_asset(client, ZH).json()
    assert (visible["homeTitle"], visible["productName"]) == ("系统首页", "并发保存")
    assert json.loads((project_dir / ZH).read_text()) == visible
