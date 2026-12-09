# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the public single-port Web against isolated product services, with no HTTP response mocks."""

import base64
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import re
import shutil
import ssl
import subprocess
from tempfile import TemporaryFile
from urllib.parse import quote, urlsplit
from uuid import uuid4

import boto3
from botocore.client import Config
import httpx
import pytest
import yaml
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from shared.asset_registry import AssetDependencyError
from shared.config import test_root as test_home
from shared.runtime_scaling_admission import new_conversations, wait_for
from shared.runtime_scaling_attachments import require_status, upload_attachment
from shared.runtime_scaling_live_run import delete_owned_object
from shared.runtime_scaling_stream import check_stream, conversation_history
from shared.runtime_scaling_voice import exchange_stt

CASE = "WEB-STATIC-ENTRY-D3-001"
pytestmark = [pytest.mark.case_id(CASE), pytest.mark.stage("D3"), pytest.mark.p0, pytest.mark.deploy]
SCENARIOS = ("http-root", "http-subpath", "https-root", "https-subpath")


@pytest.fixture(scope="module", params=SCENARIOS)
def release(request):
    """Load explicit isolated test infrastructure. No discovery or default product host."""
    home = test_home()
    try:
        config = yaml.safe_load((home / "config/web-static-entry.yaml").read_text())["releases"][request.param]
        prefix = "/nexent" if request.param.endswith("-subpath") else ""
        origin = urlsplit(config["entry"])
        assert origin.scheme == request.param.split("-", 1)[0] and origin.path == prefix
        assert origin.hostname and origin.username is None and origin.port != 0 and not origin.netloc.endswith(":")
        assert not origin.query and not origin.fragment
        if request.param == "https-root":
            assert origin.port in (None, 443), "https-root requires a public HTTPS endpoint on port 443"
        root = (home / config["owned_directory"]).resolve()
        assert root.is_relative_to(home.resolve()) and root != home.resolve()
        assert (root / ".case-owner").read_text().strip() == CASE + ":" + config["run_id"]
        keys = json.loads((root / "credentials.json").read_text())
        assert re.fullmatch(r"[a-f0-9]{32}", config["run_id"])
        ca = ssl.create_default_context(cafile=str(root / "tls-ca.pem")) if origin.scheme == "https" else True
        return {**config, "prefix": prefix, "origin": f"{origin.scheme}://{origin.netloc}",
                "directory": root, "credentials": keys, "verify": ca}
    except (KeyError, OSError, ValueError, TypeError, AssertionError) as exc:
        raise AssetDependencyError("deployment", "web_static_entry", CASE,
                                   detail="Prepare config/web-static-entry.yaml and the owned " + request.param
                                          + " release described in profile.md") from exc


def client(release, native=False):
    return httpx.Client(base_url=release["gateway"] if native else release["entry"], timeout=30,
                        verify=release["verify"], trust_env=False, follow_redirects=False)


def valid_session(reply):
    require_status(reply, 200, "Sign in through the selected product entrance")
    payload = reply.json()["data"]
    return payload["user"], payload["session"]


@contextmanager
def browser_session(release, role="user"):
    account = release["credentials"][role]
    with client(release) as session:
        response = session.post("/api/user/signin", json={k: account[k] for k in ("email", "password")})
        user, public = valid_session(response)
        assert user["id"] == account["user_id"] and "access_token" not in public and "refresh_token" not in public
        try:
            yield session
        finally:
            require_status(session.post("/api/user/logout"), 200, "Revoke the case-owned browser session")


def entries(release):
    journal = release["directory"] / "upstream.jsonl"
    return [json.loads(line) for line in journal.read_text().splitlines() if line]


def current_asset(client_, name):
    response = client_.get("/" + name)
    require_status(response, 200, "Read public branding asset")
    return response


def test_localized_html_browser_links_and_errors(release):
    with browser_session(release) as web:
        for cookie, header, expected in [("en", "zh", "en"), ("invalid", "en", "en"), ("", "", "zh")]:
            location = web.get("/newchat?from=d3", headers={
                "Cookie": "NEXT_LOCALE=" + cookie, "Accept-Language": header,
            })
            assert location.status_code in (302, 307)
            redirected = urlsplit(location.headers["location"])
            assert (redirected.path, redirected.query) == (release["prefix"] + "/" + expected + "/newchat", "from=d3")
        for path in ["/never-a-page", "/en/not-a-page", "/assets/d3-missing.js", "/api/d3-not-exposed"]:
            reply = web.get(path)
            assert reply.status_code >= 400 and 'id="root"' not in reply.text

        suffix = release["prefix"] or "/"
        cookies = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path,
                    "secure": c.secure, "httpOnly": c.has_nonstandard_attr("HttpOnly")} for c in web.cookies.jar]
        assert cookies and all(c["path"] == suffix for c in cookies if c["name"].startswith("nexent_"))
        pages = release["visible_pages"]
        assert [p["route"].split("/")[0] for p in pages] == ["agents", "evaluation", "share"]
        assert all(p["marker"] and "/" in p["route"] for p in pages)
        result = subprocess.run(["node", str(Path(__file__).with_name("browser.mjs"))], capture_output=True,
                                input=json.dumps({"entry": release["entry"], "pages": pages, "cookies": cookies,
                                                  "trustFixtureTLS": release["origin"].startswith("https:")}),
                                text=True, timeout=150)
        assert result.returncode == 0, "Playwright failed a deep-link, visible record, reload or legacy redirect assertion"


def test_browser_and_native_session_contracts(release):
    account = release["credentials"]["user"]
    refresh = "/api/user/refresh_token"
    me = "/api/conversation/list?today_start_ms=0&week_start_ms=0"
    with browser_session(release) as web, client(release, native=True) as direct:
        cookies = [c for c in web.cookies.jar if c.name.startswith(("nexent_access_token", "nexent_refresh_token"))]
        assert len(cookies) == 2 and all(c.has_nonstandard_attr("HttpOnly") for c in cookies)
        assert all(c.secure == release["origin"].startswith("https:") for c in cookies)
        tokens = {c.value for c in cookies}
        require_status(web.get(me), 200, "Protected browser business request")
        browser_user = web.get("/api/user/current_user_info").json()["data"]["user"]
        assert (browser_user["user_id"], browser_user["tenant_id"]) == (account["user_id"], account["tenant_id"])
        # HTTP clients serialize a default port without the explicit :80 or :443.
        origin = httpx.URL(release["origin"])
        different_port = origin.copy_with(port=8444 if origin.port == 8443 else 8443)
        for foreign in ("https://foreign.example.test", str(different_port)):
            require_status(web.post(refresh, headers={"Origin": foreign}), 403, "Foreign refresh")
        refreshed = web.post(refresh, headers={"Origin": str(origin), "X-Refresh-Request-Id": uuid4().hex})
        require_status(refreshed, 200, "Same-origin browser refresh")
        assert "no-store" in refreshed.headers["cache-control"] and not any(value in refreshed.text for value in tokens)
        assert set(refreshed.json()["data"]["session"]).isdisjoint({"access_token", "refresh_token"})
        refreshed_upstream = sum(row["event"] == "refresh" for row in entries(release))
        assert refreshed_upstream >= 1
        with client(release) as no_cookie:
            explicit_origin = str(origin)
            if origin.port is None:
                explicit_origin += ":443" if origin.scheme == "https" else ":80"
            empty = no_cookie.post(refresh, headers={"Origin": explicit_origin})
            require_status(empty, 204, "Refresh without a session")
            assert not empty.content and sum(row["event"] == "refresh" for row in entries(release)) == refreshed_upstream
        login = direct.post("/api/user/signin", json={k: account[k] for k in ("email", "password")})
        user, native = valid_session(login)
        assert user["id"] == account["user_id"] and native["refresh_token"] and native["access_token"]
        tokens.update([native["access_token"], native["refresh_token"]])
        native_auth = {"Authorization": "Bearer " + native["access_token"]}
        try:
            require_status(direct.get(me, headers=native_auth), 200, "Native Bearer business request")
            native_user = direct.get("/api/user/current_user_info", headers=native_auth).json()["data"]["user"]
            assert (native_user["user_id"], native_user["tenant_id"]) == (account["user_id"], account["tenant_id"])
            renewed = direct.post(refresh, json={"refresh_token": native["refresh_token"]},
                                  headers={**native_auth, "X-Refresh-Request-Id": uuid4().hex})
            require_status(renewed, 200, "Native refresh")
            updated = renewed.json()["data"]["session"]
            assert updated["access_token"] and updated["refresh_token"]
            tokens.update([updated["access_token"], updated["refresh_token"]])
            native_auth = {"Authorization": "Bearer " + updated["access_token"]}
            for path in ["/nb/v1/agents", "/api/nb/v1/agents"]:
                require_status(web.get(path, headers={"Authorization": "Bearer " + release["credentials"]["api_key"]}),
                               200, "Northbound API key")
                assert web.get(path).status_code in (401, 403)
            require_status(web.get("/nb/v1/health"), 200, "Anonymous northbound health")
        finally:
            require_status(direct.post("/api/user/logout", headers=native_auth), 200, "Revoke native test session")
    with client(release) as signed_out:
        signed_out.cookies = web.cookies
        assert signed_out.get(me).status_code in (401, 403)
    logs = list((release["directory"] / "logs").rglob("*.log"))
    assert logs and any(log.stat().st_size for log in logs), "The isolated application access logs are missing"
    for log_file in logs:
        with log_file.open("rb") as stream:
            for line in stream:
                assert all(value.encode() not in line for value in tokens), "An access log contained a session credential"


def active_subscriptions(rows):
    return {r["request"] for r in rows if r["event"] == "open"} - {
        r["request"] for r in rows if r["event"] == "close"
    }


def test_incremental_stream_disconnect_and_voice(release):
    token = release["run_id"]
    with browser_session(release) as web, httpx.Client(base_url=release["model_control"], timeout=5,
                                                       trust_env=False) as control:
        for disconnect in (False, True):
            tag = "d3-" + uuid4().hex[:12]
            conversation, = new_conversations(web, {}, 1)
            before = active_subscriptions(entries(release))
            released = False
            try:
                payload = {**release["agent"], "conversation_id": conversation, "history": [], "stream_cursor": True,
                           "query": f"runtime-stream:{token}:{tag}"}
                with web.stream("POST", "/api/agent/run", json=payload) as response:
                    frames = check_stream(response, conversation)
                    for _, _, message in frames:
                        assert message.get("type") != "error"
                        if message.get("content") == f"stream-prefix:{tag}:界🌊":
                            break
                    else:
                        pytest.fail("No first controlled event arrived before the fixture barrier")
                    assert control.get("/probe").json()["calls_by_tag"].get(tag) == 1
                    observed = active_subscriptions(entries(release)) - before
                    assert observed, "The observed upstream is not carrying this stream"
                    if not disconnect:
                        require_status(control.post("/release/" + tag), 200, "Release the tagged model invocation")
                        released = True
                        assert any(frame.get("content") == f"stream-tail:{tag}:结束🌊"
                                   for _, _, frame in frames)
                wait_for(lambda: active_subscriptions(entries(release)) == before, 15,
                         "The HTTP subscription remained open at the actual upstream")
                if disconnect:
                    require_status(control.post("/release/" + tag), 200, "Release disconnected durable Run")
                    released = True
                    wait_for(lambda: f"stream-tail:{tag}:结束🌊" in json.dumps(
                        conversation_history(web, {}, conversation), ensure_ascii=False), 30,
                        "Closing the subscriber lost the durable execution result")
            finally:
                if not released:
                    control.post("/release/" + tag)
                web.delete("/api/conversation/" + str(conversation))
                assert web.get("/api/conversation/" + str(conversation)).json()["data"] == []

        secure = release["origin"].startswith("https:")
        turn = "d3-" + uuid4().hex[:12]
        url = release["entry"].replace("http", "ws", 1) + "/api/voice/stt/ws"
        options = {"open_timeout": 8, "close_timeout": 5, "proxy": None}
        if secure:
            options["ssl"] = release["verify"]
        with pytest.raises(InvalidStatus) as denied:
            with connect(url, **options):
                pytest.fail("A voice session without credentials received an upgrade")
        assert denied.value.response.status_code in (401, 403)
        cookie = web.build_request("GET", "/api/voice/stt/ws").headers["cookie"]
        with connect(url, additional_headers={"Cookie": cookie}, **options) as socket:
            assert socket.response.status_code == 101
            socket.send(json.dumps({"model_factory": "dashscope", "api_key": token,
                                    "base_url": release["voice_provider"] + "/test-voice/stt/" + turn}))
            exchange_stt(socket, token, turn, 12)
            assert socket.close_code == 1000


def s3_client(release, signing=False):
    keys = release["credentials"]["s3"]
    return boto3.client("s3", endpoint_url=release.get("s3_signing_origin", release["s3_origin"]) if signing else release["s3_origin"], region_name=release.get("s3_region", "us-east-1"),
                        aws_access_key_id=keys["key"], aws_secret_access_key=keys["secret"],
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))


def storage_state(store, bucket, prefix):
    objects = {r["Key"] for batch in store.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
               for r in batch.get("Contents", [])}
    parts = {(r["Key"], r["UploadId"])
             for batch in store.get_paginator("list_multipart_uploads").paginate(Bucket=bucket, Prefix=prefix)
             for r in batch.get("Uploads", [])}
    return objects, parts


def test_file_range_signature_and_oversize_cleanup(release):
    # Use a sparse file to exercise the full production threshold without allocating it in memory.
    limit = release["upload_limit_bytes"]
    assert isinstance(limit, int) and 64 * 1024 <= limit <= 1100 * 1024**2
    temp = release["directory"] / "upload-temp"
    assert temp.is_dir()
    def temp_files():
        return {p.relative_to(temp) for p in temp.rglob("*") if p.is_file()}
    bucket = release["bucket"]
    user = release["credentials"]["user"]["user_id"]
    prefix = f"attachments/{user}/"
    with browser_session(release) as web, closing(s3_client(release)) as store, closing(s3_client(release, signing=True)) as signer:
        before = storage_state(store, bucket, prefix)
        temporary = temp_files()
        content = b"static web range sample " + uuid4().bytes
        name = upload_attachment(web, {}, user, "known-" + uuid4().hex + ".txt", content)
        try:
            original = web.get("/api/file/download/" + quote(name, safe="/"), params={"download": "stream"})
            require_status(original, 200, "Gateway attachment API including the attachments path segment")
            assert original.content == content
            params = {"Bucket": bucket, "Key": name}
            signed = urlsplit(signer.generate_presigned_url("get_object", Params=params, ExpiresIn=120))
            signed_path = signed.path + "?" + signed.query
            assert "X-Amz-Signature=" in signed.query
            partial = web.get(signed_path, headers={"Range": "bytes=4-12"})
            require_status(partial, 206, "Range on signed legacy object")
            assert partial.headers["content-range"] == f"bytes 4-12/{len(content)}"
            assert partial.headers["content-type"].split(";")[0] == store.head_object(**params)["ContentType"]
            assert partial.content == content[4:13] and web.get(signed_path).content == content
            short = urlsplit(signer.generate_presigned_url("get_object", Params=params, ExpiresIn=1))
            expired_path = short.path + "?" + short.query
            wait_for(lambda: web.get(expired_path).status_code == 403, 15, "Expired MinIO URL remained readable")
            assert content not in web.get(expired_path).content
            before_large = storage_state(store, bucket, prefix)
            received = sum(row["event"] == "upload" for row in entries(release))
            assert received >= 1
            with TemporaryFile() as oversized:
                oversized.truncate(limit + 1)
                rejected = web.post("/api/file/storage", data={"folder": "attachments"},
                                    files={"files": ("large-" + uuid4().hex + ".txt", oversized, "text/plain")})
            require_status(rejected, 413, "Oversize multipart upload")
            assert sum(row["event"] == "upload" for row in entries(release)) == received
            assert storage_state(store, bucket, prefix) == before_large
        finally:
            delete_owned_object(web, name, {})
        assert storage_state(store, bucket, prefix) == before and temp_files() == temporary


BRAND_ASSETS = ("locales/zh/custom.json", "locales/en/custom.json", "modelengine-logo.png")


def branding_snapshot(web):
    result = []
    for name in BRAND_ASSETS:
        response = current_asset(web, name)
        tag = response.headers["etag"]
        assert re.fullmatch(r'"[a-f0-9]{32}"', tag)
        head = web.head("/" + name)
        assert head.status_code == 200 and head.content == b"" and head.headers["etag"] == tag
        assert "no-store" in response.headers["cache-control"] and "no-store" in head.headers["cache-control"]
        result.append((tag, hashlib.sha256(response.content).hexdigest()))
    assert len({tag for tag, _ in result}) == 1
    return result


def test_public_configuration_and_atomic_branding(release):
    root = release["directory"] / "project-config" / ".web-branding"
    versions = root / "versions"
    pointer = root / "current"
    with client(release) as anonymous, browser_session(release, role="admin") as admin:
        config = anonymous.get("/api/frontend-config")
        require_status(config, 200, "Public deployment configuration")
        assert config.json() == {"shareBaseUrl": release["public_config"]["shareBaseUrl"]}
        assert "no-store" in config.headers["cache-control"]
        initial = branding_snapshot(anonymous)
        initial_version = initial[0][0].strip('"')
        assert pointer.read_text().strip() == initial_version and versions.is_dir()
        original_versions = {p.name for p in versions.iterdir()}
        product_name = "D3-" + uuid4().hex[:12]
        data = {field: json.dumps({"productName": product_name + language})
                for field, language in [("configZh", "-zh"), ("configEn", "-en")]}
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlO8agAAAAASUVORK5CYII=")
        files = {"logo2": ("logo.png", png, "image/png")}
        published = None
        try:
            saved = admin.post("/api/config/project-config", data=data, files=files, headers={"If-Match": initial[0][0]})
            require_status(saved, 200, "Save owned bilingual brand")
            new_revision = saved.headers["etag"].strip('"')
            assert re.fullmatch(r"[a-f0-9]{32}", new_revision) and new_revision not in original_versions
            published = new_revision
            changed = branding_snapshot(anonymous)
            assert all(tag == saved.headers["etag"] for tag, _ in changed)
            for lang in ("zh", "en"):
                rev = anonymous.get("/locales/" + lang + "/custom.json", params={"rev": published})
                assert rev.json()["productName"] == product_name + "-" + lang
            assert current_asset(anonymous, BRAND_ASSETS[2]).content == png
            # The owned seed has no optional browser-tab override, so it uses the new system icon.
            assert current_asset(anonymous, "browser-tab-logo.jpg").content == png
            failed_data = {k: json.dumps({"productName": "unpublished"}) for k in data}
            failed_files = {"logo2": ("other.png", png + b"other-marker", "image/png")}
            denied = anonymous.post("/api/config/project-config", data=failed_data, files=failed_files)
            assert denied.status_code in (401, 403) and branding_snapshot(anonymous) == changed
            # Make the atomic activation fail after staging. Only the case-owned volume is touched.
            blocker = root / "current.new"
            blocker.mkdir()
            try:
                failed = admin.post("/api/config/project-config", data=failed_data, files=failed_files,
                                    headers={"If-Match": saved.headers["etag"]})
                assert failed.status_code >= 500
            finally:
                blocker.rmdir()
            assert branding_snapshot(anonymous) == changed
            assert {p.name for p in versions.iterdir()} == original_versions | {published}
        finally:
            if published:
                restore = root / ("d3-restore-" + uuid4().hex)
                restore.write_text(initial_version)
                restore.replace(pointer)
                shutil.rmtree(versions / published)
        assert branding_snapshot(anonymous) == initial
