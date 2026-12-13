# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Actual HTTP/service/PostgreSQL pin contract in a disposable schema."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import null, select, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from management.api.conversation import workbench_pins as routes
from management.db.conversation import pins as workbench_pin_db
from infrastructure.rdb.client import db_client
from management.db.models import AgentInfo, ConversationRecord


@pytest.fixture(params=["UTC", "Asia/Shanghai", "America/New_York"])
def persistence(monkeypatch, request):
    schema = "wb_pin_test_" + uuid4().hex
    engine = db_client.engine.execution_options(schema_translate_map={"nexent": schema})
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
        ConversationRecord.__table__.create(connection)
        AgentInfo.__table__.create(connection)
    try:
        with Session(engine) as session, session.begin():
            for id, owner, config, deleted in [
                (1, "owner", {}, "N"), (2, "owner", {}, "N"),
                (3, "owner", None, "N"), (4, "other", {}, "N"),
                (5, "owner", {}, "Y"),
            ]:
                session.add(ConversationRecord(
                    conversation_id=id, conversation_title=f"History {id}",
                    created_by=owner, updated_by=owner,
                    workbench_config=null() if config is None else config,
                    create_time=datetime(2026, 1, 1), update_time=datetime(2026, 1, 2), delete_flag=deleted,
                ))

        @contextmanager
        def sessions():
            with Session(engine) as session, session.begin():
                session.execute(text("SELECT set_config('TimeZone', :zone, true)"), {"zone":request.param})
                yield session

        monkeypatch.setattr(workbench_pin_db, "get_db_session", sessions)
        identities = {"Bearer owner": ("owner", "tenant"), "Bearer other": ("other", "tenant"), "Bearer other-tenant": ("owner", "elsewhere")}
        monkeypatch.setattr(routes, "get_current_user_id", lambda token: identities.get(token, (None, None)))
        app = FastAPI()
        app.include_router(routes.router, prefix="/api")
        yield engine, app
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))


@pytest.mark.case_id("CHAT-SIDEBAR-D3-001")
@pytest.mark.stage("D3")
def test_authenticated_postgres_pin_persistence(persistence):
    engine, app = persistence
    first = TestClient(app, headers={"Authorization": "Bearer owner"})
    second = TestClient(app, headers={"Authorization": "Bearer owner"})

    def save(client, id, pinned=True):
        response = client.put(f"/api/conversation/{id}/workbench_pin", json={"pinned": pinned})
        assert response.status_code == 200, response.text
        return response.json()["data"]["items"]

    def read(client):
        response = client.get("/api/conversation/workbench_pins")
        assert response.status_code == 200, response.text
        return response.json()["data"]["items"]

    def ids(items):
        return [item["conversation_id"] for item in items]

    started = datetime.now(timezone.utc).replace(tzinfo=None)
    original = save(first, 1)
    assert save(second, 1) == original
    state = save(first, 2)
    assert ids(state) == [2, 1]
    assert state[0]["pinned_at"] > state[1]["pinned_at"]
    assert read(second) == state
    assert ids(save(second, 1, False)) == [2]
    state = save(first, 1)
    assert ids(state) == [1, 2]
    assert state[0]["pinned_at"] > original[0]["pinned_at"]

    save(first, 1, False)
    save(first, 2, False)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda id: save(TestClient(app, headers={"Authorization": "Bearer owner"}), id), [1, 2, 1, 2]))
    assert all(results)
    state = read(second)
    assert set(ids(state)) == {1, 2}
    assert len(state) == 2
    assert state[0]["pinned_at"] > state[1]["pinned_at"]
    with Session(engine) as session:
        pins = session.scalars(select(ConversationRecord).where(ConversationRecord.workbench_pinned_at.is_not(None))).all()
        assert {pin.conversation_id for pin in pins} == {1, 2}
        assert all(pin.created_by == "owner" and pin.updated_by == "owner" for pin in pins)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert all(pin.workbench_pinned_at.tzinfo is None and started <= pin.workbench_pinned_at <= now for pin in pins)
        stored = {pin.conversation_id: pin.workbench_pinned_at for pin in pins}
        for item in state:
            wire = datetime.fromisoformat(item["pinned_at"])
            assert wire.tzinfo == timezone.utc
            assert wire.replace(tzinfo=None) == stored[item["conversation_id"]]
        conversations = session.scalars(select(ConversationRecord)).all()
        assert all(c.conversation_title == f"History {c.conversation_id}" for c in conversations)
        assert all(c.create_time == datetime(2026, 1, 1) and c.update_time == datetime(2026, 1, 2) for c in conversations)

    assert read(TestClient(app, headers={"Authorization": "Bearer other-tenant"})) == state
    for token in ["Bearer other"]:
        client = TestClient(app, headers={"Authorization": token})
        assert read(client) == []
        assert client.put("/api/conversation/3/workbench_pin", json={"pinned": True}).status_code == 404
    for id in [4, 5, 999]:
        assert first.put(f"/api/conversation/{id}/workbench_pin", json={"pinned": True}).status_code == 404
    assert TestClient(app).get("/api/conversation/workbench_pins").status_code == 401
    assert first.put("/api/conversation/1/workbench_pin", json={"pinned": "true"}).status_code == 422
    assert first.put("/api/conversation/0/workbench_pin", json={"pinned": True}).status_code == 422
    assert read(first) == state
    with_agent_chat = save(first, 3)
    assert ids(with_agent_chat) == [3, *ids(state)]
    assert with_agent_chat[0]["conversation_type"] == "agent_chat"
    assert with_agent_chat[1:] == state
    assert read(second) == with_agent_chat
    assert read(TestClient(app, headers={"Authorization": "Bearer other"})) == []
    assert save(second, 3, False) == state
    with Session(engine) as session:
        agent_chat = session.get(ConversationRecord, 3)
        assert agent_chat.workbench_pinned_at is None
        assert agent_chat.conversation_title == "History 3"
        assert agent_chat.update_time == datetime(2026, 1, 2)
    with Session(engine) as session, session.begin():
        conversation = session.get(ConversationRecord, state[0]["conversation_id"])
        conversation.delete_flag = "Y"
    assert ids(read(second)) == [state[1]["conversation_id"]]
