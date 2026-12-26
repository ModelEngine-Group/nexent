# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""HTTP contracts for local collaborator version updates and deletion conflicts."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from contracts.errors.exceptions import AgentRelationConflict
from management.api.agent import configuration as agent
from management.services.agent import authorization, configuration as service, versions

pytestmark = [pytest.mark.case_id("AGENT-COLLABORATOR-VERSIONS-D2-001"), pytest.mark.stage("D2")]


@pytest.fixture
def client(monkeypatch):
    def authenticate(authorization):
        if not authorization:
            raise HTTPException(401, "Authentication required")
        return authorization, "tenant"

    monkeypatch.setattr(agent, "get_current_user_id", authenticate)
    monkeypatch.setattr(agent, "record_security_event", Mock())
    app = FastAPI()
    app.include_router(agent.agent_config_router, prefix="/api")
    with TestClient(app) as client:
        yield client


def test_conditional_relationship_write(client, monkeypatch):
    draft = {2: 2, 3: 4}
    published = {2: 3, 3: 5}

    def save(*, expected_relations, related_agents, **_):
        if expected_relations != draft:
            return False
        requested = {row["agent_id"]: row["version_no"] for row in related_agents}
        if any(requested[key] != draft[key] and requested[key] != published[key] for key in requested):
            raise AgentRelationConflict("collaborator_version_changed")
        draft.update(requested)
        return True

    monkeypatch.setattr(service, "is_system_agent", lambda *_: False)
    monkeypatch.setattr(service, "get_user_tenant_by_user_id", lambda _: {"user_role": "USER"})
    monkeypatch.setattr(service, "has_permission",
                        lambda roles, action, *, tenant_id: bool(roles) and action == "agent:edit" and tenant_id == "tenant")
    monkeypatch.setattr(authorization, "query_agent_records_for_nl2agent",
                        lambda **_: [{"agent_id": 1, "version_no": 0, "created_by": "owner"}])
    monkeypatch.setattr(authorization, "get_user_role_by_tenant", lambda **_: "USER")
    monkeypatch.setattr(authorization, "resolve_agent_list_permission",
                        lambda role, record, user_id: "EDIT" if record["created_by"] == user_id else "READ_ONLY")
    monkeypatch.setattr(service, "query_sub_agent_relations", lambda *_: [])
    monkeypatch.setattr(service, "authorize_debug_version", lambda *_: {})
    monkeypatch.setattr(service, "update_related_agents", save)

    def post(token, first, second):
        def rows(pins):
            return [{"agent_id": key, "version_no": value} for key, value in pins.items()]

        return client.post("/api/agent/update", headers={"authorization": token} if token else {}, json={
            "agent_id": 1, "related_agents": rows({2: first, 3: second}),
            "expected_related_agents": rows({2: 2, 3: 4}),
        })

    assert post(None, 3, 4).status_code == 401
    assert post("readonly", 3, 4).status_code == 403
    stale = post("owner", 3, 6)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "collaborator_version_changed"
    assert draft == {2: 2, 3: 4}
    assert post("owner", 3, 4).status_code == 200
    concurrent = post("owner", 3, 5)
    assert concurrent.status_code == 409
    assert concurrent.json()["detail"]["code"] == "collaborator_binding_changed"
    assert draft == {2: 3, 3: 4}


@pytest.mark.parametrize("parent_version", [0, 1], ids=["draft", "published"])
def test_referenced_version_delete_conflict(client, monkeypatch, parent_version):
    references = [{"agent_id": 1, "version_no": parent_version, "display_name": "Parent"}]
    monkeypatch.setattr(versions, "is_system_agent", lambda *_: False)
    monkeypatch.setattr(versions, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(versions, "lock_agent_versions", Mock())
    monkeypatch.setattr(versions, "search_version_by_version_no", lambda *_, **__: {"version_no": 2})
    monkeypatch.setattr(versions, "query_current_version_no", lambda *_, **__: 3)
    monkeypatch.setattr(versions, "reject_collaborator_references",
                        Mock(side_effect=AgentRelationConflict("agent_version_in_use", references)))
    delete = Mock()
    monkeypatch.setattr(versions, "delete_version", delete)

    response = client.delete("/api/agent/2/versions/2", headers={"authorization": "owner"})
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "agent_version_in_use", "details": {"references": references}}
    delete.assert_not_called()
