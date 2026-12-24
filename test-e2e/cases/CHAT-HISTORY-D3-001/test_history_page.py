# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read paginated conversation history and automation results over Management HTTP and PostgreSQL."""

import json
from statistics import median
from time import perf_counter

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from shared.automation_run_fixture import run_store

from contracts.conversation.messages import encode_history_cursor
from gateway.exposure.registry import default_registry
from management.api.automation import agent_automation
from management.api.conversation import management as conversation_management
from infrastructure.rdb.automation_execution import update_run
from management.db.models import ConversationMessage, ConversationRecord, ConversationSourceImage, ConversationSourceSearch

pytestmark = [pytest.mark.case_id("CHAT-HISTORY-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
def api_client(monkeypatch, run_store):
    def identity(authorization):
        return {
            "other-user": ("other", "tenant"),
            "other-tenant": ("owner", "other"),
        }.get(authorization, ("owner", "tenant"))

    monkeypatch.setattr(conversation_management, "get_current_user_id", identity)
    monkeypatch.setattr(agent_automation, "_get_current_user", identity)
    app = FastAPI()
    app.include_router(conversation_management.router, prefix="/api")
    app.include_router(agent_automation.router, prefix="/api")
    with TestClient(app) as client:
        yield client


def _seed_messages(store, count):
    with store.sessions() as session:
        session.execute(text(f"""
            INSERT INTO {store.schema}.conversation_message_t
                (message_id, conversation_id, message_index, message_role,
                 message_content, message_source, status, created_by, delete_flag)
            SELECT number, 1, number - 1,
                CASE WHEN number % 2 = 1 THEN 'user' ELSE 'assistant' END,
                repeat('Conversation history fixture. ', 8), 'AUTOMATION', 'completed', 'owner', 'N'
            FROM generate_series(1, :count) AS number
        """), {"count": count})
        session.execute(text(f"""
            INSERT INTO {store.schema}.conversation_message_unit_t
                (unit_id, message_id, conversation_id, unit_index, unit_type,
                 unit_content, unit_status, delete_flag)
            SELECT number, number, 1, 0, 'final_answer',
                'Saved assistant reply ' || number || '. ' || repeat('Fixture text. ', 10), 'completed', 'N'
            FROM generate_series(2, :count, 2) AS number
        """), {"count": count})
        for number in range(100, count + 1, 100):
            session.add(ConversationSourceSearch(
                message_id=number, conversation_id=1, unit_id=number,
                source_title=f"Source {number}", delete_flag="N",
            ))
            session.add(ConversationSourceImage(
                message_id=number, conversation_id=1,
                image_url=f"https://example.test/image/{number}", delete_flag="N",
            ))
    with store.sessions() as session:
        session.execute(text(f"ANALYZE {store.schema}.conversation_message_t"))
        session.execute(text(f"ANALYZE {store.schema}.conversation_message_unit_t"))


def _timed_read(client, params=None):
    start = perf_counter()
    response = client.get("/api/conversation/1", params=params)
    duration_ms = (perf_counter() - start) * 1000
    assert response.status_code == 200, response.text[:400]
    return response.json()["data"][0], duration_ms, len(response.content)


def _ids(detail):
    return [row["message_id"] for row in detail["message"]]


def test_walk_fifty_thousand_messages(api_client, run_store):
    _seed_messages(run_store, 50_000)
    full, baseline_ms, baseline_bytes = _timed_read(api_client)
    assert "next_cursor" not in full
    assert _ids(full) == list(range(1, 50_001))
    first_reads = [_timed_read(api_client, {"turn_limit": 20}) for _ in range(5)]
    first, _, first_bytes = first_reads[0]
    assert first["message"] == full["message"][-40:]
    assert first_bytes < baseline_bytes / 100
    assert first["message"][-1]["picture"] == ["https://example.test/image/50000"]
    run = run_store.new_run()
    update_run(run["run_id"], {"assistant_message_id": 100, "status": "SUCCEEDED"})
    start = perf_counter()
    linked = api_client.get(f"/api/agent/automations/runs/{run['run_id']}/result")
    result_ms = (perf_counter() - start) * 1000
    assert linked.status_code == 200
    assert linked.json()["data"] == full["message"][99]

    with run_store.sessions() as session:
        session.add_all([
            ConversationMessage(
                message_id=number, conversation_id=1, message_index=number - 1, message_role=role,
                message_content="Appended automation turn", message_source="AUTOMATION", delete_flag="N",
            )
            for number, role in [(50_001, "user"), (50_002, "assistant")]
        ])
    fresh, _, _ = _timed_read(api_client, {"turn_limit": 20})
    assert _ids(fresh)[-2:] == [50_001, 50_002]

    page = first
    older_times = []
    oldest_id = 49_961
    while page["next_cursor"]:
        page, elapsed_ms, _ = _timed_read(api_client, {"cursor": page["next_cursor"]})
        assert _ids(page) == list(range(oldest_id - 40, oldest_id))
        oldest_id -= 40
        older_times.append(elapsed_ms)
    assert oldest_id == 1
    assert len(older_times) == 1249
    with run_store.sessions() as session:
        stored = session.scalar(text(f"SELECT count(*) FROM {run_store.schema}.conversation_message_t"))
    assert stored == 50_002
    print("HISTORY_BENCHMARK", json.dumps({
        "legacy_ms": round(baseline_ms, 2),
        "legacy_bytes": baseline_bytes,
        "first_ms": [round(timing, 2) for _, timing, _ in first_reads],
        "first_bytes": first_bytes,
        "older_median_ms": round(median(older_times), 2),
        "older_p95_ms": round(sorted(older_times)[int(len(older_times) * 0.95)], 2),
        "older_last_ms": round(older_times[-1], 2),
        "older_total_ms": round(sum(older_times), 2),
        "linked_result_ms": round(result_ms, 2),
        "linked_result_bytes": len(linked.content),
    }))


def test_run_result_and_invalid_cursors(api_client, run_store):
    _seed_messages(run_store, 100)
    run = run_store.new_run()
    update_run(run["run_id"], {"assistant_message_id": 100, "status": "SUCCEEDED"})
    path = f"/api/agent/automations/runs/{run['run_id']}/result"
    exposure = default_registry().match("GET", path)
    assert (exposure.target, exposure.credential_kinds) == ("management", ("session",))
    response = api_client.get(path)
    assert response.status_code == 200
    reply = response.json()["data"]
    assert reply["message_id"] == 100
    assert reply["message"][0]["content"].startswith("Saved assistant reply 100.")
    assert reply["search"][0]["title"] == "Source 100"
    assert [api_client.get(path, headers={"Authorization": actor}).status_code
            for actor in ("other-user", "other-tenant")] == [404, 404]

    missing = run_store.new_run()
    response = api_client.get(f"/api/agent/automations/runs/{missing['run_id']}/result")
    assert response.status_code == 200 and response.json()["data"] is None
    for cursor in ("not-a-cursor", encode_history_cursor(999, 20)):
        assert api_client.get("/api/conversation/1", params={"cursor": cursor}).status_code == 400
    assert api_client.get("/api/conversation/1", params={"turn_limit": 101}).status_code == 422


def test_legacy_positions_and_retries(api_client, run_store):
    with run_store.sessions() as session:
        session.add(ConversationRecord(conversation_id=2, created_by="other", delete_flag="N"))
        session.add_all([
            ConversationMessage(
                message_id=message_id, conversation_id=conversation, message_index=position,
                message_role=role, message_content="Saved", delete_flag=flag,
            )
            for message_id, conversation, position, role, flag in [
                (1, 1, 0, "user", "N"), (2, 1, 1, "assistant", "N"),
                (3, 1, 2, "user", "N"), (4, 1, 3, "assistant", "N"),
                (5, 1, 3, "assistant", "N"), (6, 1, 4, "user", "Y"),
                (7, 1, None, "assistant", "N"), (8, 2, 5, "assistant", "N"),
            ]
        ])

    first, _, _ = _timed_read(api_client, {"turn_limit": 1})
    retry, _, _ = _timed_read(api_client, {"turn_limit": 1, "cursor": first["next_cursor"]})
    oldest, _, _ = _timed_read(api_client, {"turn_limit": 1, "cursor": retry["next_cursor"]})
    full, _, _ = _timed_read(api_client)
    assert _ids(first) == [7]
    assert _ids(retry) == [3, 4, 5]
    assert _ids(oldest) == [1, 2]
    assert oldest["next_cursor"] is None
    assert oldest["message"] + retry["message"] + first["message"] == full["message"]
    denied = api_client.get("/api/conversation/2", params={"turn_limit": 20})
    assert denied.json()["data"] == []


def test_question_directory_reads_bounded_windows_at_scale(api_client, run_store):
    _seed_messages(run_store, 50_000)
    with run_store.sessions() as session:
        session.execute(text(f"""
            UPDATE {run_store.schema}.conversation_message_t
            SET message_content = repeat('long stored answer ', 600)
            WHERE message_id = 102
        """))
        session.add(ConversationMessage(
            message_id=50_001, conversation_id=1, message_index=100,
            message_role="user", message_content="Conversation history fixture.",
            status="completed", delete_flag="N",
        ))
    directory = "/api/conversation/1/questions"
    metrics = {}

    def measured(label, path, params=None):
        samples = []
        for _ in range(5):
            started = perf_counter()
            response = api_client.get(path, params=params)
            samples.append((perf_counter() - started) * 1000)
            assert response.status_code == 200, response.text[:500]
        metrics[label] = {"median_ms": round(median(samples), 2), "bytes": len(response.content)}
        return response.json()["data"]

    def ids(page):
        return [item["message_id"] for item in page["items"]]

    recent = measured("directory_recent", directory)
    assert set(recent) == {"items", "next_cursor"}
    assert ids(recent) == list(range(49_921, 50_000, 2))
    older = measured("directory_older", directory, {"cursor": recent["next_cursor"]})
    assert ids(older) == list(range(49_841, 49_921, 2))
    deep = measured("directory_deep", directory, {"cursor": encode_history_cursor(1, 52)})
    assert ids(deep) == list(range(25, 105, 2))
    assert all(set(item) == {"message_id", "summary", "create_time", "has_attachment"} for item in deep["items"])
    assert deep["items"][-1]["summary"].endswith("…")
    preview = measured("hover", f"{directory}/101/preview")
    assert preview["reply_excerpt"].startswith("long stored answer ") and len(preview["reply_excerpt"]) == 400
    window = measured("jump", "/api/conversation/1", {"around_message_id": 101})[0]
    assert _ids(window) == [*range(93, 102), 50_001, *range(102, 111)]
    older_window = measured("window_older", "/api/conversation/1", {"cursor": window["next_cursor"]})[0]
    newer_window = measured("window_newer", "/api/conversation/1", {"newer_cursor": window["newer_cursor"]})[0]
    assert _ids(older_window) == list(range(53, 93))
    assert _ids(newer_window) == list(range(111, 151))
    assert newer_window["newer_cursor"]
    assert "next_cursor" not in newer_window
    latest = api_client.get("/api/conversation/1", params={"around_message_id": 49_999}).json()["data"][0]
    assert latest["newer_cursor"] is None
    earliest = api_client.get("/api/conversation/1", params={"around_message_id": 1}).json()["data"][0]
    assert earliest["next_cursor"] is None
    assert all(metrics[name]["bytes"] < 12_000 for name in ("directory_recent", "directory_older", "directory_deep", "hover"))
    assert api_client.get(directory, params={"cursor": encode_history_cursor(2, 52)}).status_code == 400
    assert api_client.get("/api/conversation/1", params={"around_message_id": 102}).status_code == 404
    assert api_client.get("/api/conversation/1", params={"around_message_id": 101, "turn_limit": 20}).status_code == 400
    other = {"Authorization": "other-user"}
    assert api_client.get("/api/conversation/1", params={"newer_cursor": encode_history_cursor(2, 52)}).status_code == 400
    assert api_client.get("/api/conversation/1", params={"newer_cursor": window["newer_cursor"]}, headers=other).json()["data"] == []
    assert api_client.get(directory, headers=other).json()["data"]["items"] == []
    assert api_client.get(f"{directory}/101/preview", headers=other).status_code == 404
    assert api_client.get("/api/conversation/1", params={"around_message_id": 101}, headers=other).status_code == 404
    print("QUESTION_DIRECTORY_BENCHMARK", json.dumps(metrics))
