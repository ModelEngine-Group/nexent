# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the authenticated source API through real routes, resource DAC and tickets."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.file import delivery, management as api, ticket
from management.services.file.source import authorization as sources
from management.services.knowledge_base.file import reader
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope

pytestmark = [pytest.mark.case_id("KB-SOURCE-READ-D2-001"), pytest.mark.stage("D2")]
KEY = "knowledge_base/report 1.txt"
DOWNLOAD = "/api/file/download/" + KEY
PREVIEW = "/api/file/preview/" + KEY
BATCH = "/api/file/storage/batch-urls"
CONTENT = b"retained source"


@pytest.fixture
def files(monkeypatch):
    state = SimpleNamespace(actor="creator", tenant="a", grants=[], operations=[])
    row = dict(object_name=KEY, tenant_id="a", knowledge_id=1, index_name="reports",
               storage_object_id=11, status="COMMITTED", bucket_name="fixtures")

    @contextmanager
    def ledger(tenant, user, *, context):
        scope = SimpleNamespace(service_role="management", system=False, resource_prefix=None,
                                actor_id=user, tenant_id=tenant)
        yield SimpleNamespace(scope=scope, query=lambda *args, **kwargs: SimpleNamespace(
            items=[row] if tenant == "a" else [], next_cursor=None))

    @contextmanager
    def ports(actor, *, context):
        scope = SimpleNamespace(service_role="management", system=False, resource_prefix=None,
                                actor_id=actor.user_id, tenant_id=actor.tenant_id)
        kb = dict(resource_tenant_id="a", knowledge_id=1, index_name="reports", created_by="creator",
                  knowledge_sources="elasticsearch", knowledge_grants=state.grants)
        resource = SimpleNamespace(scope=scope, query=lambda *args, **kwargs: SimpleNamespace(
            items=[kb], next_cursor=None))
        yield resource, SimpleNamespace(scope=scope), lambda tenant: SimpleNamespace(scope=scope)

    async def inline(name, action, *args, **kwargs):
        return action(*args)

    async def inventory(prefix, limit):
        return [{"key": KEY}]

    async def prepare(object_name):
        state.operations.append("prepare")
        return object_name, "text/plain", len(CONTENT)

    def stat(key):
        state.operations.append("stat")
        return SimpleNamespace(size=len(CONTENT), content_type="text/plain", ref=SimpleNamespace(version="one"))

    async def stream(key, request, start=None, end=None, *, version=None):
        assert key == KEY
        state.operations.append("open")

        async def chunks():
            yield CONTENT if start is None else CONTENT[start:end + 1]

        return chunks()

    async def download(key, request):
        return await stream(key, request), "text/plain"

    async def read(key, request):
        state.operations.append("read")
        return CONTENT, "text/plain"

    monkeypatch.setattr(sources.environment, "MINIO_DEFAULT_BUCKET", "fixtures")
    monkeypatch.setattr(sources.environment, "JWT_SECRET", "isolated-test-secret")
    monkeypatch.setattr(sources, "run_blocking", inline)
    monkeypatch.setattr(ticket, "run_blocking", inline)
    monkeypatch.setattr(ticket, "_stat_download", stat)
    monkeypatch.setattr(ticket, "open_preview", stream)
    monkeypatch.setattr(sources, "ledger_record_ports", ledger)
    monkeypatch.setattr(sources, "KnowledgeFileReader", lambda: reader.KnowledgeFileReader(ports=ports))
    monkeypatch.setattr(reader.KnowledgeFileAuthorization, "identity", lambda self, **kwargs: (
        {"tenant_id": state.tenant, "user_roles": ["DEV"]}, [7]))
    monkeypatch.setattr(reader, "attach_knowledge_grants", lambda rows: rows)
    monkeypatch.setattr("permission.authorization.dac.get_role_permissions", lambda *a, **kw: {"kb:view"})
    monkeypatch.setattr(api, "get_current_user_id", lambda auth: (state.actor, state.tenant))
    monkeypatch.setattr(api, "list_files_impl", inventory)
    monkeypatch.setattr(api, "resolve_preview_file", prepare)
    monkeypatch.setattr(api, "open_preview", stream)
    monkeypatch.setattr(delivery, "open_download", download)
    monkeypatch.setattr(delivery, "read_download", read)
    app = FastAPI()
    app.include_router(api.file_management_config_router, prefix="/api")
    with TestClient(app) as client:
        yield client, state


@pytest.mark.parametrize("tenant", ["a", "b"], ids=["ungranted", "foreign"])
def test_private_source_denied_before_io(files, tenant):
    client, state = files
    state.actor, state.tenant = "reader", tenant
    for mode in ("ignore", "redirect", "stream", "base64"):
        response = client.get(DOWNLOAD, params={"download": mode}, follow_redirects=False)
        assert response.status_code == 403
        assert "location" not in response.headers and KEY not in response.text
    assert client.get(PREVIEW, headers={"Range": "bytes=0-1"}).status_code == 403
    assert client.get("/api/file/storage").json() == {"total": 0, "files": []}
    batch = client.post(BATCH, json={"object_names": [KEY, "attachments/reader/own.txt"]})
    assert batch.status_code == 200
    first, second = batch.json()["results"]
    assert first["success"] is False and not first.get("url")
    assert second["success"] and second["url"]
    assert not state.operations


def test_reader_links_require_live_grants(files):
    client, state = files
    assert client.get(DOWNLOAD, params={"download": "stream"}).content == CONTENT
    state.actor = "reader"
    state.grants.append(GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 7))
    preview = client.get(PREVIEW, headers={"Range": "bytes=0-2"})
    assert preview.status_code == 206 and preview.content == CONTENT[:3]
    assert preview.headers["cache-control"] == "private, no-store"
    links = [
        client.get(DOWNLOAD).json()["url"],
        client.get(DOWNLOAD, params={"download": "redirect"}, follow_redirects=False).headers["location"],
        client.post(BATCH, json={"object_names": [KEY]}).json()["results"][0]["url"],
        client.get("/api/file/storage").json()["files"][0]["url"],
    ]
    for link in links:
        result = client.get(link)
        assert result.status_code == 200 and result.content == CONTENT
        assert result.headers["cache-control"] == "private, no-store"
    part = client.get(links[0], headers={"Range": "bytes=1-3"})
    assert part.status_code == 206 and part.content == CONTENT[1:4]
    state.operations.clear()
    assert client.get(links[0] + "changed").status_code == 403
    state.actor = "creator"
    assert client.get(links[0]).status_code == 403
    state.actor = "reader"
    state.grants.clear()
    for link in links:
        result = client.get(link)
        assert result.status_code == 403 and CONTENT not in result.content
    assert not state.operations
