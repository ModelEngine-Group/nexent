# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP and authorization contract for manual memory drafts."""

from contextlib import nullcontext
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.memory import memory_long_term as api
from management.services.memory import long_term as service


def test_draft_contract(monkeypatch):
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    monkeypatch.setattr(api, "get_current_user_id", lambda *_: ("u", "t"))
    monkeypatch.setattr(api, "get_user_tenant_by_user_id", lambda *_: {"user_roles": ["USER"]})
    monkeypatch.setattr(service, "try_scope_lock", lambda *_: nullcontext(True))
    draft = {"revision": "r1", "parent_version_id": 1, "content": "new"}
    database = MagicMock()
    database.get_draft.return_value = draft
    database.save_draft.side_effect = [draft, None]
    database.publish_draft.side_effect = [None, {"version_id": 2}]
    monkeypatch.setattr(service, "memory_long_term_db", database)
    save = {"content": "new", "expected_revision": None, "parent_version_id": 1}
    publish = {"revision": "r1", "expected_active_version_id": 1}
    path = "/memory/long-term"
    assert client.get(path + "/tenant/draft").json() is None
    assert client.put(path + "/tenant/draft", json=save).status_code == 403
    assert client.post(path + "/tenant/draft/publish", json=publish).status_code == 403
    assert client.get(path + "/user/draft").json() == draft
    assert client.put(path + "/user/draft", json=save).json() == draft
    assert client.put(path + "/user/draft", json=save).status_code == 409
    assert client.put(path + "/user/draft", json={**save, "content": "x" * 10001}).status_code == 422
    assert client.post(path + "/user/draft/publish", json=publish).status_code == 409
    assert client.post(path + "/user/draft/publish", json=publish).status_code == 201
    database.publish_draft.assert_called_with("t", "user", "u", "u", "r1", 1)
    monkeypatch.setattr(service, "try_scope_lock", lambda *_: nullcontext(False))
    assert client.put(path + "/user/draft", json=save).status_code == 409
    assert client.post(path + "/user/draft/publish", json=publish).status_code == 409
