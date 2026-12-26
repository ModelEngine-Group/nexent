# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read-only checks through the configured Web origin and its real Gateway."""

import os
from urllib.parse import urlsplit

import httpx
import pytest

from shared.asset_registry import AssetDependencyError
from shared.case_evidence import write_case_evidence

CASE = "WEB-STATIC-SMOKE-D3-001"
pytestmark = [pytest.mark.case_id(CASE), pytest.mark.stage("D3"), pytest.mark.p0, pytest.mark.deploy]


@pytest.fixture
def web():
    base = os.environ.get("NEXENT_BASE_URL", "").rstrip("/")
    if not base:
        raise AssetDependencyError("deployment", "web_origin", CASE, detail="Configure environment.yaml base_url")
    with httpx.Client(base_url=base, trust_env=False, timeout=10, follow_redirects=False) as client:
        yield client


def test_locale_and_static_routes(web):
    prefix = web.base_url.path.rstrip("/")
    for cookie, language, expected in [("en", "zh", "en"), ("invalid", "en", "en"), ("", "", "zh")]:
        response = web.get("/newchat?from=d3", headers={
            "Cookie": "NEXT_LOCALE=" + cookie, "Accept-Language": language,
        })
        assert response.status_code in (302, 307)
        target = urlsplit(response.headers["location"])
        assert (target.path, target.query) == (f"{prefix}/{expected}/newchat", "from=d3")
    for locale in ("zh", "en"):
        page = web.get(f"/{locale}/newchat")
        assert page.status_code == 200 and "text/html" in page.headers["content-type"]
        assert 'id="root"' in page.text
        assert f'<base data-nexent-base href="{prefix}/"' in page.text
    missing = web.get("/assets/d3-missing.js")
    assert missing.status_code == 404 and 'id="root"' not in missing.text
    write_case_evidence("web-routes", {"redirects": 3, "localized_pages": 2, "missing_asset": 404})


def test_same_origin_gateway_and_public_config(web):
    version = web.get("/api/tenant_config/deployment_version")
    assert version.status_code == 200 and "application/json" in version.headers["content-type"]
    assert version.json().get("deployment_version")
    config = web.get("/api/frontend-config")
    assert config.status_code == 200 and "no-store" in config.headers["cache-control"]
    assert set(config.json()) == {"shareBaseUrl"}
    missing = web.get("/api/d3-not-exposed")
    assert missing.status_code == 404 and "application/json" in missing.headers["content-type"]
    assert 'id="root"' not in missing.text
    write_case_evidence("web-gateway", {"version": 200, "public_config": 200, "missing_api": 404})
