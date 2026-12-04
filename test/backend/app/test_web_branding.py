# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP contract of the Management project branding router."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.configuration import web_branding
from management.services.configuration.web_branding import BrandingStore


def test_branding_http_contract(tmp_path):
    app = FastAPI()
    app.include_router(web_branding.router)
    store = BrandingStore(tmp_path, Path(__file__).resolve().parents[3] / "frontend/public", 10)
    app.dependency_overrides[web_branding.configured_store] = lambda: store
    app.dependency_overrides[web_branding._is_super_admin] = lambda: False
    with TestClient(app) as client:
        denied = client.post("/config/project-config", content=b"invalid multipart")
        assert denied.status_code == 403
        assert denied.json() == {"message": "Super admin access required"}
        assert not store.state.exists()
        url = "/web_branding/assets/locales/en/custom.json"
        head = client.head(url)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["content-type"] == "application/json; charset=utf-8"
        assert head.headers["cache-control"] == "no-store"
        app.dependency_overrides[web_branding._is_super_admin] = lambda: True
        headers = {"if-match": head.headers["etag"]}
        form = {"configZh": "{}", "configEn": '{"productName":"Updated"}'}
        saved = client.post("/config/project-config", data=form, headers=headers)
        assert saved.status_code == 200 and saved.json() == {"message": "success update"}
        assert saved.headers["etag"] != head.headers["etag"]
        conflict = client.post("/config/project-config", data=form, headers=headers)
        assert conflict.status_code == 412
        invalid = client.post("/config/project-config", data={**form, "configZh": "[]"})
        assert invalid.status_code == 400
        assert client.get(url).json()["productName"] == "Updated"
        assert client.get(url, params={"rev": head.headers["etag"].strip('"')}).json()["productName"] == "Nexent"
        assert client.get("/web_branding/assets/unknown").status_code == 404
        pending = store.pointer.with_suffix(".new")
        pending.mkdir()
        failed = client.post("/config/project-config", data={"configZh": "{}", "configEn": '{"productName":"Lost"}'})
        assert failed.status_code == 503
        assert client.get(url).headers["etag"] == saved.headers["etag"]
        assert client.get(url).json()["productName"] == "Updated"
