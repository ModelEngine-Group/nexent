# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP contract of the Management project branding router."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.configuration import web_branding
from management.services.configuration.web_branding import BrandingStore


def test_branding_http_contract(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(web_branding.router)
    store = BrandingStore(tmp_path, Path(__file__).resolve().parents[3] / "frontend/public", 10)
    app.dependency_overrides[web_branding.configured_store] = lambda: store
    app.dependency_overrides[web_branding._is_super_admin] = lambda: False
    url = "/web_branding/assets/locales/en/custom.json"
    save_url = "/config/project-config"
    with TestClient(app) as client:
        denied = client.post(save_url, content=b"invalid multipart")
        assert denied.status_code == 403
        assert denied.json() == {"message": "Super admin access required"}
        assert not list(tmp_path.iterdir())

        head = client.head(url)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["content-type"] == "application/json; charset=utf-8"
        assert head.headers["cache-control"] == "no-store"
        assert "etag" not in head.headers
        initial = client.get(url)
        assert initial.json()["productName"] == "Nexent"
        assert initial.json()["aboutConfig"] == "close"
        locale_urls = [f"/web_branding/assets/locales/{locale}/custom.json" for locale in ("zh", "en")]
        assert all(client.get(locale_url).json()["aboutConfig"] == "close" for locale_url in locale_urls)
        assert int(head.headers["content-length"]) == len(initial.content)
        app.dependency_overrides[web_branding._is_super_admin] = lambda: True
        headers = {"If-Match": '"00000000000000000000000000000000"'}
        for name in ("First", "Latest"):
            form = {"configZh": '{"aboutConfig":"open"}',
                    "configEn": f'{{"productName":"{name}","aboutConfig":"open"}}'}
            saved = client.post(save_url, data=form, headers=headers)
            assert saved.status_code == 200 and saved.json() == {"message": "success update"}
            assert "etag" not in saved.headers
            assert all(client.get(locale_url).json()["aboutConfig"] == "open" for locale_url in locale_urls)

        reopened = BrandingStore(tmp_path, store.defaults, 10)
        app.dependency_overrides[web_branding.configured_store] = lambda: reopened
        assert all(client.get(locale_url).json()["aboutConfig"] == "open" for locale_url in locale_urls)
        hidden = client.post(save_url, data={"configZh": '{"aboutConfig":"close"}',
                                            "configEn": '{"aboutConfig":"close"}'})
        assert hidden.status_code == 200
        assert all(client.get(locale_url).json()["aboutConfig"] == "close" for locale_url in locale_urls)
        app.dependency_overrides[web_branding.configured_store] = lambda: store

        current = client.get(url, params={"rev": "0" * 32})
        assert current.status_code == 200 and current.json()["productName"] == "Latest"
        assert "etag" not in current.headers
        assert current.headers["cache-control"] == "no-store"
        invalid = client.post(save_url, data={**form, "configZh": "[]"})
        assert invalid.status_code == 400
        assert client.post(save_url, data={**form, "homeLogo": "not a file"}).status_code == 400
        jpg = bytes.fromhex("ffd8ff") + b"home"
        uploaded = client.post(save_url, data=form, files={"homeLogo": ("home.jpg", jpg, "image/jpeg")})
        assert uploaded.status_code == 200
        image = client.get("/web_branding/assets/home-logo.jpg")
        assert image.content == jpg and image.headers["content-type"] == "image/jpeg"
        assert client.get("/web_branding/assets/unknown").status_code == 404

        locale = tmp_path / "locales/en/custom.json"
        locale.write_bytes(b"{")
        assert client.get(url).status_code == 503
        assert locale.read_bytes() == b"{"
        repaired = client.post(save_url, data={"configZh": "{}", "configEn": '{"homeTitle":"Repaired"}'})
        assert repaired.status_code == 200
        assert client.get(url).json()["homeTitle"] == "Repaired"
        assert client.get(url).json()["FILE_UPLOAD_SIZE_LIMIT"] == 10

        def fail_publish(*args, **kwargs):
            raise OSError("Simulated storage failure")

        monkeypatch.setattr(store, "publish", fail_publish)
        failed = client.post(save_url, data={"configZh": "{}", "configEn": '{"productName":"Lost"}'})
        assert failed.status_code == 503
        assert client.get(url).json()["homeTitle"] == "Repaired"
        assert not (tmp_path / ".web-branding").exists()
