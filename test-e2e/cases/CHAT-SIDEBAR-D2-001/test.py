# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D2: repeated conversation deletion shares one HTTP error contract."""

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.access.authentication import AuthenticatedIdentity, CredentialKind
from contracts.errors.exceptions import ConversationNotFoundError
from management.api.conversation import management as conversation_api
from management.api.identity import dependency as identity_dependency
from management.api.northbound.gates import conversations as northbound_gates
from web.server.exception_handlers import register_exception_handlers

pytestmark = [pytest.mark.case_id("CHAT-SIDEBAR-D2-001"), pytest.mark.stage("D2")]

IDENTITY = AuthenticatedIdentity("user-1", "tenant-1", kind=CredentialKind.API_KEY, token_id=42)
EXPECTED_NOT_FOUND = {
    "code": "NOT_FOUND",
    "message": "Resource not found",
    "status": 404,
    "requestId": "req-delete-contract",
}


@pytest.fixture
def api(monkeypatch):
    async def missing(cid, uid, tenant_id=None):
        raise ConversationNotFoundError(
            f"Conversation {cid} does not exist or has been deleted"
        )

    monkeypatch.setattr(
        conversation_api, "get_current_user_id", lambda authorization: ("user-1", "tenant-1")
    )
    monkeypatch.setattr(conversation_api, "delete_conversation_service", missing)
    monkeypatch.setattr(northbound_gates, "delete_conversation_service", missing)
    monkeypatch.setattr(
        "web.server.security_audit.record_security_event", Mock()
    )

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(conversation_api.router, prefix="/api")
    app.include_router(northbound_gates.nb_conversation_router)
    app.dependency_overrides[identity_dependency.unified_identity] = lambda: IDENTITY
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_repeated_delete_returns_shared_not_found_contract(api):
    headers = {"X-Request-ID": "req-delete-contract"}
    internal = api.delete("/api/conversation/42", headers=headers)
    northbound = api.delete("/nb/v1/conversations/42", headers=headers)

    assert internal.status_code == northbound.status_code == 404
    assert internal.json() == northbound.json() == EXPECTED_NOT_FOUND
    assert "does not exist" not in internal.text
    assert "does not exist" not in northbound.text


def test_unexpected_delete_failure_is_sanitized(api, monkeypatch):
    async def broken(cid, uid, tenant_id=None):
        raise RuntimeError("database password=secret")

    monkeypatch.setattr(conversation_api, "delete_conversation_service", broken)
    response = api.delete("/api/conversation/42", headers={"X-Request-ID": "req-delete-failure"})

    assert response.status_code == 500
    assert response.json() == {"message": "Failed to delete conversation"}
    assert "database password=secret" not in response.text
