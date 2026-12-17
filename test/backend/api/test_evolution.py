# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.evolution import tasks


def client(monkeypatch):
    monkeypatch.setattr(tasks, "get_current_user_info", lambda *_: ("u", "t", "zh"))
    app = FastAPI()
    app.include_router(tasks.router)
    return TestClient(app)


def test_preview_denies_spoofed_identity(monkeypatch):
    response = client(monkeypatch).post(
        "/evolution/tasks/preview",
        json={
            "title": "demo",
            "agent_id": 1,
            "agent_version_no": 7,
            "evaluation_set_id": 1,
            "primary_evaluator_id": 1,
            "tenant_id": "another",
        },
    )
    assert response.status_code == 422


def test_task_filter_authorization_and_order(monkeypatch):
    monkeypatch.setattr(tasks.views, "list_tasks", lambda user, tenant, **kw: [user, tenant, kw["agent_id"]])
    response = client(monkeypatch).get("/evolution/tasks?agent_id=2")
    assert response.json() == ["u", "t", 2]


def test_routes_registered_for_sessions_only():
    document = json.loads(
        (Path(__file__).resolve().parents[3] / "backend/gateway/exposure/registry.json").read_text("utf-8")
    )
    entries = {(r["method"], r["path"]): r["credential_kinds"] for r in document["routes"]}
    for route in tasks.router.routes:
        assert entries[(next(iter(route.methods)), "/api" + route.path)] == ["session"]


def test_diagnosis_accepts_only_identifiers_and_one_execution_for_deep(monkeypatch):
    from management.api.evolution import attribution

    app = FastAPI()
    app.include_router(attribution.router)
    monkeypatch.setattr(tasks, "get_current_user_info", lambda *_: ("u", "t", "zh"))
    caller = TestClient(app)
    reply = dict(conversation_id=1, assistant_message_id=2, reply_revision=1, feedback_revision=0)
    for body in (dict(sources=[]), dict(sources=[dict(reply, user_id="other")]),
                 dict(sources=[reply, dict(reply, assistant_message_id=3)], mode="deep"),
                 dict(sources=[reply], source_type="execution"), dict(sources=[reply], mode="automatic")):
        assert caller.post("/attribution/analyze", json=body).status_code == 422
    routes = json.loads((Path(__file__).parents[3] / "backend/gateway/exposure/registry.json").read_text())["routes"]
    route, = [r for r in routes if r["path"] == "/api/attribution/analyze"]
    assert (route["method"], route["target"], route["credential_kinds"]) == ("POST", "management", ["session"])
