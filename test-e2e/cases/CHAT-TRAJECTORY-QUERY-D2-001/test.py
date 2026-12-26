# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise actual HTTP routers, opaque references and private OTLP files."""

import json
import os
from datetime import timedelta

import pytest
from ops.services.trajectory.primitives import QueryError

from nexent.monitor.trajectory.store import parse_time

pytestmark = [
    pytest.mark.case_id("CHAT-TRAJECTORY-QUERY-D2-001"),
    pytest.mark.stage("D2"),
]


def get(harness, path, *, actor="admin", **params):
    response = harness.client.get(
        path, params=params, headers={"Authorization": actor} if actor else {}
    )
    assert response.headers["cache-control"] == "private,no-store"
    return response


def data(response):
    assert response.status_code == 200, response.text
    assert response.json()["code"] == 0
    return response.json()["data"]


def snapshot(harness, **params):
    return data(
        get(
            harness,
            "/trajectory/conversations/123/snapshot",
            trajectory_id=harness.run.id,
            **params,
        )
    )


def test_trj_query_complete_subtree_and_static_node_paging(harness):
    first = snapshot(harness, limit=1)
    pages, ids = [first], set()
    while True:
        page = pages[-1]
        assert len(page["nodes"]) + len(page["context_nodes"]) <= 500
        for node in page["nodes"]:
            assert node["id"] not in ids
            ids.add(node["id"])
        if not page["next_cursor"]:
            break
        pages.append(snapshot(harness, cursor=page["next_cursor"], limit=1))
    assert len(ids) == 5
    root = next(
        n for page in pages for n in page["nodes"] if n["id"] == harness.run.root
    )
    assert root["display_trace_id"] == "123"
    assert root["user"] == root["user_id"] == "u1"
    assert (
        root["usage"]["total"] == 50 and root["usage"]["scope"] == "execution_subtree"
    )
    assert root["model_call_count"] == 2 and root["tool_call_count"] == 1
    assert root["direct_child_count"] == 3
    models = [n for page in pages for n in page["nodes"] if n["kind"] == "model"]
    assert all(n["ttft_ms"] == 25 and n["throughput"] == 5 for n in models)
    assert all(n["reasoning"]["text"] == "真实返回的思考" for n in models)
    assert all(n["display_trace_id"] == n["id"] for n in models)
    assert all(
        len(n["source"]["trace_id"]) == 32
        and isinstance(n["source"]["export_seq"], str)
        for n in models
    )
    assert (
        get(
            harness,
            "/trajectory/conversations/123/snapshot",
            trajectory_id=harness.run.id,
            cursor=first["next_cursor"] + "x",
        ).status_code
        == 422
    )
    assert (
        get(
            harness,
            "/trajectory/conversations/123/snapshot",
            trajectory_id=harness.run.id,
            limit=501,
        ).status_code
        == 422
    )


def test_trj_query_multiple_statuses_and_models(harness):
    path = "/trajectory/records"
    harness.add_run(agent="8", model="model,b", status="failed")
    harness.add_conversation("124")
    harness.add_run("124", model="model-c")
    harness.add_conversation("125")
    harness.add_run("125", model="other")
    filters = {"view": "conversation", "status": ["error", "success"], "model": ["model-a", "model-c", "model-a"]}
    pages = [data(get(harness, path, **filters, page_size=1, page=page)) for page in (1, 2)]
    assert all(page["total"] == 2 and len(page["items"]) == 1 for page in pages)
    rows = {page["items"][0]["conversation_id"]: page["items"][0] for page in pages}
    assert set(rows) == {"123", "124"}
    assert rows["123"]["status"] == "error" and rows["123"]["matching_execution_count"] == 1
    assert rows["123"]["round_count"] == 2
    assert data(get(harness, path, **filters, agent_id="8"))["total"] == 0
    assert data(get(harness, path, model=["model,b", "absent"], status=["error", "cancelled"]))["total"] == 1
    assert get(harness, path, status=["bad", "success"]).status_code == 422
    assert get(harness, path, status=["expired", "error"]).status_code == 422


def test_trj_query_whole_result_metrics_filters_and_fresh_pages(harness):
    second = harness.add_run(
        duration=3000, ttft=0, agent="8", status="failed", model="model-b"
    )
    harness.add_conversation("124", "t2", "u2")
    harness.add_run("124", duration=2000)
    first = data(
        get(
            harness,
            "/trajectory/records",
            actor="su",
            page_size=1,
            sort_by="duration_ms",
            sort_order="asc",
        )
    )
    assert first["total"] == 3 and len(first["items"]) == 1
    assert first["summary"]["conversation_count"] == 2
    assert first["summary"]["duration"]["mean_ms"] == 2000
    assert first["summary"]["duration"]["p90_ms"] == 2800
    assert first["summary"]["ttft"]["sample_count"] == 6
    assert first["summary"]["ttft"]["p50_ms"] == 25
    assert first["items"][0]["duration_ms"] == 1000
    harness.add_run(duration=4000)
    second_page = data(
        get(
            harness,
            "/trajectory/records",
            actor="su",
            page_size=1,
            page=2,
            sort_by="duration_ms",
            sort_order="asc",
        )
    )
    assert second_page["total"] == 4
    assert second_page["items"][0]["duration_ms"] == 2000
    assert "query_id" not in first and "query_id" not in second_page
    assert data(get(harness, "/trajectory/records", actor="su"))["total"] == 4
    filtered = data(
        get(
            harness,
            "/trajectory/records",
            agent_id="8",
            model="model-b",
            status="error",
            id_query=second.model1,
        )
    )
    assert filtered["total"] == 1 and filtered["items"][0]["trajectory_id"] == second.id
    assert filtered["summary"]["ttft"]["p50_ms"] == 0
    assert (
        data(get(harness, "/trajectory/records", model="absent"))["summary"][
            "duration"
        ]["p50_ms"]
        is None
    )
    assert (
        get(harness, "/trajectory/records", started_from="2026-01-01").status_code
        == 422
    )
    assert get(harness, "/trajectory/records", agent_id="007").status_code == 422
    assert get(harness, "/trajectory/records", tenant_id="t2").status_code == 404
    assert get(harness, "/trajectory/records", actor="user").status_code == 403
    conversation = data(
        get(harness, "/trajectory/records", view="conversation", id_query=second.model1)
    )
    assert conversation["total"] == 1
    row = conversation["items"][0]
    assert row["round_count"] == 3 and row["matching_execution_count"] == 1
    assert row["status"] == "success" and row["duration_ms"] == 8000
    assert conversation["summary"]["duration"]["mean_ms"] == 3000
    assert conversation["summary"]["conversation_duration"]["p50_ms"] == 3000
    assert (
        data(get(harness, "/trajectory/records", view="conversation", status="error"))[
            "total"
        ]
        == 0
    )
    detail = data(
        get(
            harness,
            "/trajectory/conversations/123",
            limit=1,
        )
    )
    assert detail["executions"][0]["round_no"] == 1
    harness.add_run(status="failed", duration=7000)
    remaining = data(
        get(
            harness,
            "/trajectory/conversations/123",
            cursor=detail["next_cursor"],
            limit=20,
        )
    )
    assert [run["round_no"] for run in remaining["executions"]] == [2, 3]
    current = data(
        get(
            harness,
            "/trajectory/records",
            view="conversation",
            id_query=second.model1,
            query_id="obsolete-client-reference",
        )
    )
    assert current["items"][0]["status"] == "error"
    assert (
        data(get(harness, "/trajectory/records", view="conversation"))["items"][0][
            "status"
        ]
        == "error"
    )
    harness.add_conversation("125", "t1", "u1")
    missing = data(
        get(harness, "/trajectory/records", view="conversation", status="not_captured")
    )
    assert missing["total"] == 1 and missing["items"][0]["conversation_id"] == "125"
    assert missing["items"][0]["duration_ms"] is None
    assert missing["summary"]["duration"]["sample_count"] == 0
    harness.now[0] += timedelta(days=40)
    cleaned = data(harness.client.post(
        "/trajectory/cleanup", json={"before_days": 30}, headers={"Authorization": "admin"}
    ))
    assert cleaned["deleted_runs"] > 0
    expired = data(
        get(harness, "/trajectory/records", view="conversation", status="expired")
    )
    assert expired["total"] == 1 and expired["items"][0]["status"] is None
    assert expired["summary"]["duration"]["sample_count"] == 0
    assert get(harness, "/trajectory/records", status="expired").status_code == 422
    harness.service.seconds = -1
    assert get(harness, "/trajectory/records").status_code == 503


@pytest.mark.parametrize("writer_locked", [False, True])
def test_trj_query_keyless_references_remain_scoped_and_can_be_refreshed(harness, writer_locked):
    from contextlib import nullcontext

    from ops.services.trajectory.primitives import ReferenceStore

    from nexent.monitor.trajectory.store import CaptureIdentity

    owner = CaptureIdentity("t1", "u1", "123", "7")
    guard = harness.store._session(owner) if writer_locked else nullcontext()
    with guard:
        view = snapshot(harness)
        tool = next(node for node in view["nodes"] if node["kind"] == "tool")
        content_id = tool["output"]["content_id"]
        assert get(harness, "/trajectory/conversations/123/contents/" + content_id).status_code == 200
    assert len(content_id) == 32 and int(content_id, 16) >= 0
    prefix = "/trajectory/conversations/123/contents/"
    assert get(harness, prefix + content_id).status_code == 200
    for invalid in [content_id + "x", "a" * 32, view["snapshot_id"]]:
        response = get(harness, prefix + invalid)
        assert response.status_code == 422
        assert "text" not in response.json().get("data", {})
    assert get(harness, prefix + content_id, actor="admin2").status_code == 422
    assert get(harness, prefix + content_id, actor="user").status_code == 403
    harness.service.references = ReferenceStore()
    assert get(harness, prefix + content_id).status_code == 422
    refreshed = snapshot(harness)
    new_id = next(node for node in refreshed["nodes"] if node["kind"] == "tool")[
        "output"
    ]["content_id"]
    assert new_id != content_id
    assert get(harness, prefix + new_id).status_code == 200


def test_trj_query_shared_references_survive_service_switch(harness, monkeypatch):
    import fakeredis
    from ops.api.trajectory import routes as api
    from ops.services.trajectory.primitives import ReferenceStore
    from ops.services.trajectory.redis_cache import RedisByteCache
    from ops.services.trajectory.inspection import TrajectoryService

    server = fakeredis.FakeServer()
    clients = [fakeredis.FakeRedis(server=server) for _ in range(2)]
    try:
        services = [TrajectoryService(
            harness.store, harness.service.catalog,
            ReferenceStore(cache=RedisByteCache(client, namespace="references")),
        ) for client in clients]
        monkeypatch.setattr(api, "get_service", lambda: services[0])
        harness.add_run()
        directory = data(get(harness, "/trajectory/conversations/123", limit=1))
        first = snapshot(harness, limit=1)
        complete = snapshot(harness)
        tool = next(n for n in complete["nodes"] if n["kind"] == "tool")
        content_id = tool["output"]["content_id"]
        prefix = "/trajectory/conversations/123/contents/"
        before = data(get(harness, prefix + content_id))

        monkeypatch.setattr(api, "get_service", lambda: services[1])
        second = snapshot(harness, cursor=first["next_cursor"], limit=1)
        assert second["snapshot_id"] and second["nodes"][0]["id"] != first["nodes"][0]["id"]
        assert data(get(harness, prefix + content_id))["text"] == before["text"]
        assert get(harness, prefix + content_id, actor="admin2").status_code == 422
        page = data(get(harness, "/trajectory/conversations/123", cursor=directory["next_cursor"], limit=1))
        assert [run["round_no"] for run in page["executions"]] == [2]
    finally:
        for client in clients:
            client.close()


@pytest.mark.parametrize("body_bytes", [1024 * 1024, 4 * 1024 * 1024])
def test_trj_query_large_unicode_content_roundtrip_and_reference_scope(
    harness, body_bytes
):
    body = ('中文😀\\"\n' * ((body_bytes // len('中文😀\\"\n'.encode())) + 1)) + "\n"
    harness.run = harness.add_run(body=body)
    view = snapshot(harness)
    tool = next(n for n in view["nodes"] if n["kind"] == "tool")
    output = tool["output"]
    assert output["char_count"] == len(body) and output["byte_count"] == len(
        body.encode()
    )
    assert output["text"] == body[: len(output["text"])] and not output["complete"]
    content_id = output["content_id"]
    path = "/trajectory/conversations/123/contents/" + content_id
    pieces, offset = [], 0
    while True:
        chunk = data(get(harness, path, offset=offset, limit=1048576))
        assert len(chunk["text"].encode()) <= 1048576
        pieces.append(chunk["text"])
        assert chunk["next_offset"] > offset
        offset = chunk["next_offset"]
        if chunk["complete"]:
            break
    assert "".join(pieces) == body
    assert get(harness, path + "x").status_code == 422
    assert get(harness, path, actor="admin2").status_code == 422
    assert get(harness, path.replace("/123/", "/124/")).status_code == 404
    assert get(harness, path, limit=1048577).status_code == 422
    forged = harness.service.references.resolve(content_id, "content")
    forged["field"] = "internal_file"
    bad = harness.service.references.issue("content", forged)
    assert (
        get(harness, "/trajectory/conversations/123/contents/" + bad).status_code == 422
    )


def test_trj_query_message_byte_pages_keep_original_bounds(harness):
    path = "/trajectory/conversations/123"
    original = {i: f"{i}:" + "😀" * 4096 for i in range(1, 201)}
    harness.catalog.chat["123"] = dict(original)
    params = {"include": "messages", "limit": len(original)}
    received = []
    for index in range(4):
        response = get(harness, path, **params)
        page = data(response)
        assert len(response.content) <= 2 * 1024 * 1024
        assert [run["trajectory_id"] for run in page["executions"]] == [harness.run.id]
        assert page["coverage"]["retention_window"]["execution_count"] == 1
        assert page["next_cursor"] is None
        assert page["messages"]
        chat = page["coverage"]["chat"]
        assert chat["message_id_upper"] == "200"
        assert chat["has_more"] is bool(page["message_cursor"])
        for message in page["messages"]:
            message_id = int(message["message_id"])
            assert message["preview"] == original[message_id][:4096]
            assert not message["complete"]
            received.append(message_id)
        if index == 0:
            assert len(received) < len(original) and page["message_cursor"]
            harness.catalog.chat["123"][201] = "Later message"
            harness.add_run()
        if not page["message_cursor"]:
            break
        params["message_cursor"] = page["message_cursor"]
    assert page["message_cursor"] is None
    assert received == list(original)
    content = data(get(harness, path + "/contents/" + page["messages"][-1]["content_id"]))
    assert content["complete"] and content["text"] == original[200]
    fresh = data(get(harness, path, include="messages", limit=1))
    assert fresh["coverage"]["chat"]["message_id_upper"] == "201"
    assert fresh["coverage"]["retention_window"]["execution_count"] == 2


def test_trj_query_conversation_and_message_snapshot_bounds(harness, monkeypatch):
    harness.catalog.chat["123"] = {1: "第一条😀", 2: "第二条", 3: "第三条"}
    initial = data(
        get(harness, "/trajectory/conversations/123", include="messages", limit=1)
    )
    assert initial["trace_id"] == initial["conversation_id"] == "123"
    assert initial["coverage"]["chat"]["complete"] is True
    assert initial["coverage"]["chat"]["has_more"] is True
    assert initial["coverage"]["chat"]["message_id_upper"] == "3"
    assert initial["coverage"]["retention_window"]["execution_count"] == 1
    assert initial["coverage"]["retention_window"]["basis"] == "manifest"
    harness.add_run()
    harness.catalog.chat["123"][4] = "新消息"
    ids = [m["message_id"] for m in initial["messages"]]
    cursor = initial["message_cursor"]
    while cursor:
        page = data(
            get(
                harness,
                "/trajectory/conversations/123",
                include="messages",
                message_cursor=cursor,
                limit=1,
            )
        )
        ids.extend(m["message_id"] for m in page["messages"])
        assert len(page["executions"]) == 1
        assert page["coverage"]["chat"]["complete"] is True
        assert page["coverage"]["chat"]["message_id_upper"] == "3"
        assert page["coverage"]["retention_window"]["execution_count"] == 1
        cursor = page["message_cursor"]
    assert ids == ["1", "2", "3"]
    assert page["coverage"]["chat"]["has_more"] is False
    content = (
        "/trajectory/conversations/123/contents/" + initial["messages"][0]["content_id"]
    )
    assert data(get(harness, content))["text"] == "第一条😀"
    harness.catalog.chat["123"][1] = "已修改"
    assert get(harness, content).status_code == 409
    for replacement in ["响应前修改", None]:
        before = data(
            get(harness, "/trajectory/conversations/123", include="messages", limit=1)
        )
        reference = before["messages"][0]["content_id"]
        original_recheck = harness.service.recheck

        def changed_on_final_authorization(
            *args, original=original_recheck, value=replacement, **kwargs
        ):
            row = original(*args, **kwargs)
            if value is None:
                del harness.catalog.chat["123"][1]
            else:
                harness.catalog.chat["123"][1] = value
            return row

        with monkeypatch.context() as patch:
            patch.setattr(harness.service, "recheck", changed_on_final_authorization)
            response = get(
                harness, "/trajectory/conversations/123/contents/" + reference
            )
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "snapshot_reset"
        harness.catalog.chat["123"][1] = "已修改"
    fresh = data(get(harness, "/trajectory/conversations/123"))
    assert "messages" not in fresh
    assert fresh["coverage"]["chat"]["complete"] is None
    assert fresh["coverage"]["chat"]["reasons"] == ["not_requested"]
    assert len(fresh["executions"]) == 2
    old = harness.add_run(age_days=31)
    assert harness.store.cleanup(old.identity, before_days=30)["deleted_runs"] == 1
    hidden_expiry = data(get(harness, "/trajectory/conversations/123", limit=1))
    assert hidden_expiry["executions"][0]["availability"] == "available"
    assert "expired" in hidden_expiry["coverage"]["conversation"]["reasons"]
    assert hidden_expiry["coverage"]["conversation"]["has_more"] is True
    assert hidden_expiry["coverage"]["retention_window"]["execution_count"] == 2


def test_trj_query_cleanup_fixed_cutoff_revocation_and_expiry(harness, caplog):
    caplog.set_level("INFO", logger="nexent.monitor.trajectory.audit")
    harness.run = harness.add_run(age_days=10)
    view = snapshot(harness)
    body = next(n for n in view["nodes"] if n["kind"] == "tool")["output"]["content_id"]
    response = harness.client.post(
        "/trajectory/cleanup",
        json={"before_days": 7},
        headers={"Authorization": "admin"},
    )
    result = data(response)
    assert response.headers["cache-control"] == "private,no-store"
    assert result["deleted_runs"] == 1 and result["deleted_bytes"] > 0
    assert result["done"] and result["next_cursor"] is None
    (event,) = [
        json.loads(record.getMessage().removeprefix("trajectory.cleanup "))
        for record in caplog.records
        if record.getMessage().startswith("trajectory.cleanup ")
    ]
    assert event["source"] == "manual" and event["actor_id"] == "admin"
    assert event["tenant_id"] == "t1" and event["before_days"] == 7
    assert event["cutoff_at"] == result["cutoff_at"]
    assert event["deleted_runs"] == result["deleted_runs"]
    assert event["deleted_bytes"] == result["deleted_bytes"]
    assert event["status"] == "success" and event["counts_complete"]
    assert (
        get(harness, "/trajectory/conversations/123/contents/" + body).status_code
        == 410
    )
    assert (
        get(
            harness,
            "/trajectory/conversations/123/snapshot",
            trajectory_id=harness.run.id,
            snapshot_id=view["snapshot_id"],
        ).status_code
        == 409
    )
    for days in [0, -1, 1.5, True, 366]:
        assert (
            harness.client.post(
                "/trajectory/cleanup",
                json={"before_days": days},
                headers={"Authorization": "admin"},
            ).status_code
            == 422
        )
    assert (
        harness.client.post(
            "/trajectory/cleanup",
            json={"before_days": 7, "path": "/tmp"},
            headers={"Authorization": "admin"},
        ).status_code
        == 422
    )
    assert (
        harness.client.post(
            "/trajectory/cleanup",
            json={"before_days": 7},
            headers={"Authorization": "user"},
        ).status_code
        == 403
    )
    with (
        harness.store._root() as root,
        root.lock(".cleanup.lock"),
    ):
        busy = harness.client.post(
            "/trajectory/cleanup",
            json={"before_days": 7},
            headers={"Authorization": "admin"},
        )
        assert busy.status_code == 409 and busy.headers["retry-after"] == "2"
    events = [
        json.loads(record.getMessage().removeprefix("trajectory.cleanup "))
        for record in caplog.records
        if record.getMessage().startswith("trajectory.cleanup ")
    ]
    assert len(events) == 2
    assert events[-1]["status"] == "failed"
    assert events[-1]["error_code"] == "cleanup_busy"
    assert not events[-1]["counts_complete"]
    harness.catalog.members.remove(("t1", "u1"))
    assert get(harness, "/trajectory/conversations/123").status_code == 404


def test_trj_query_storage_states_and_tenant_migration(harness):
    harness.add_conversation("125")
    assert (
        data(get(harness, "/trajectory/conversations/125"))["availability"]
        == "not_captured"
    )
    assert get(harness, "/trajectory/conversations/123", actor=None).status_code == 401
    assert (
        get(harness, "/trajectory/conversations/123", actor="user").status_code == 403
    )
    assert (
        get(harness, "/trajectory/conversations/123", actor="admin2").status_code == 404
    )
    identity = harness.run.identity
    with harness.store._session(identity) as folder:
        fd = folder.open(harness.run.id + ".otlp.jsonl", os.O_WRONLY)
        os.pwrite(fd, b"X", 0)
        os.close(fd)
    corrupt = get(
        harness, "/trajectory/conversations/123/snapshot", trajectory_id=harness.run.id
    )
    assert (
        corrupt.status_code == 503
        and corrupt.json()["detail"]["code"] == "trajectory_corrupt"
    )
    harness.catalog.members.add(("t2", "u1"))
    harness.catalog.rows["123"]["tenant_id"] = "t2"
    assert (
        get(harness, "/trajectory/conversations/123", actor="admin2").status_code == 404
    )
    assert all(
        item["conversation_id"] != "123"
        for item in data(get(harness, "/trajectory/records", actor="su"))["items"]
    )
    marker = harness.root / ".storage-root.json"
    marker.unlink()
    assert get(harness, "/trajectory/conversations/125").status_code == 503


def test_trj_query_facets_and_only_declared_trajectory_routes(harness):
    harness.add_run(agent="8", model="other-model")
    options = data(
        get(
            harness, "/trajectory/records", facet="agents", target_user_id="u1", limit=1
        )
    )
    assert len(options["items"]) == 1 and options["next_cursor"]
    following = data(
        get(
            harness,
            "/trajectory/records",
            facet="agents",
            target_user_id="u1",
            limit=1,
            cursor=options["next_cursor"],
        )
    )
    assert options["items"][0]["id"] != following["items"][0]["id"]
    users = data(get(harness, "/trajectory/records", facet="users", actor="su"))
    assert {r["id"] for r in users["items"]} == {"u1", "u2"}
    models = data(get(harness, "/trajectory/records", facet="models", search="OTHER"))
    assert [m["id"] for m in models["items"]] == ["other-model"]
    paths = harness.app.openapi()["paths"]
    routes = {
        path: set(operations)
        for path, operations in paths.items()
        if path.startswith("/trajectory/")
    }
    assert routes == {
        "/trajectory/records": {"get"},
        "/trajectory/steps/search": {"post"},
        "/trajectory/conversations/{conversation_id}": {"get"},
        "/trajectory/conversations/{conversation_id}/snapshot": {"get"},
        "/trajectory/conversations/{conversation_id}/contents/{content_id}": {"get"},
        "/trajectory/cleanup": {"post"},
        "/trajectory/cleanup/schedule": {"get", "put"},
        # Archive exchange has its own contract on the same router.
        "/trajectory/conversations/{conversation_id}/export": {"post"},
        "/trajectory/import": {"post"},
        "/trajectory/imports": {"get", "post"},
        "/trajectory/imports/{import_id}": {"get", "delete"},
    }


def test_trj_query_existing_directory_admin_branch_and_user_reuse(harness):
    own = harness.client.get(
        "/conversation/agent_groups", headers={"Authorization": "user"}
    )
    assert own.status_code == 200 and own.json()["data"]["included"] == [
        {"group_key": "agent:7"}
    ]
    own_conversations = harness.client.get(
        "/conversation/agent_groups/agent:7/conversations",
        headers={"Authorization": "user"},
    )
    assert own_conversations.status_code == 200
    users = harness.client.post(
        "/users/list",
        json={"tenant_id": "t1", "page": 1, "page_size": 20},
        headers={"Authorization": "admin"},
    )
    assert users.status_code == 200 and users.json()["pagination"]["total"] == 1
    assert users.json()["data"] == [{"user_id": "u1"}]
    branch = "/conversation/agent_groups"
    assert (
        data(get(harness, branch, view="trajectory", target_user_id="u1"))["items"][0][
            "agent_id"
        ]
        == "7"
    )
    assert (
        data(
            get(
                harness,
                branch + "/agent:7/conversations",
                view="trajectory",
                target_user_id="u1",
            )
        )["items"][0]["conversation_id"]
        == "123"
    )
    assert (
        get(
            harness, branch, view="trajectory", actor="user", target_user_id="u1"
        ).status_code
        == 403
    )
    assert get(harness, branch, view="trajectory").status_code == 422
    assert (
        get(harness, branch, view="trajectory", target_user_id="u2").status_code == 404
    )
    harness.add_conversation("125", agent=None, category="workbench")
    unknown = data(
        get(
            harness,
            branch,
            view="trajectory",
            target_user_id="u1",
            category="workbench",
        )
    )
    assert (
        unknown["items"][0]["group_key"] == "other"
        and unknown["included"] == unknown["pinned"] == []
    )
    harness.catalog.rows["123"]["agent_id"] = "8"
    switched = data(get(harness, branch, view="trajectory", target_user_id="u1"))
    assert switched["items"][0]["group_key"] == "agent:8"
    assert len(snapshot(harness)["nodes"]) == 5
    with harness.store._session(harness.run.identity) as folder:
        assert folder.read_json("meta.json")["agent_id"] == "7"
    # Two scoped groups give a signed cursor, which cannot be moved to another owner.
    harness.add_conversation("126", agent="9")
    page = data(get(harness, branch, view="trajectory", target_user_id="u1", limit=1))
    assert page["next_cursor"] and len(page["next_cursor"]) <= 2048
    assert (
        get(
            harness,
            branch,
            view="trajectory",
            target_user_id="u1",
            category="workbench",
            cursor=page["next_cursor"],
        ).status_code
        == 422
    )
    assert (
        harness.client.get(
            branch, params={"target_user_id": "u1"}, headers={"Authorization": "user"}
        ).status_code
        == 422
    )
    too_many = [("include_agent_id", "7")] * 101 + [
        ("view", "trajectory"),
        ("target_user_id", "u1"),
    ]
    assert (
        harness.client.get(
            branch, params=too_many, headers={"Authorization": "admin"}
        ).status_code
        == 422
    )


def test_trj_query_fragment_final_precedence_and_unknown_metrics(harness):
    harness.run = harness.add_run(fragment=True, missing_usage=True, duration=20)
    view = snapshot(harness)
    assert len(view["nodes"]) == 5
    root = next(n for n in view["nodes"] if n["id"] == harness.run.root)
    assert root["usage"]["total"] is None and not root["usage"]["complete"]
    assert root["usage"]["known"]["total"] == 25
    assert root["model_call_count"] == 2 and root["duration_ms"] == 20
    model = next(n for n in view["nodes"] if n["id"] == harness.run.model1)
    assert model["output"]["text"] == "回答" and model["usage"]["total"] is None


def test_trj_query_cleanup_batches_and_cursor_scope(harness):
    for number in range(124, 227):
        harness.add_conversation(str(number))
        harness.add_run(str(number), age_days=8)
    response = harness.client.post(
        "/trajectory/cleanup",
        json={"before_days": 7},
        headers={"Authorization": "admin"},
    )
    first = data(response)
    assert first["deleted_runs"] == 100 and first["scanned_runs"] <= 1000
    assert not first["done"] and first["next_cursor"]
    for actor, days, cursor in [
        ("admin2", 7, first["next_cursor"]),
        ("admin", 8, first["next_cursor"]),
        ("admin", 7, first["next_cursor"] + "x"),
    ]:
        assert (
            harness.client.post(
                "/trajectory/cleanup",
                json={"before_days": days, "cursor": cursor},
                headers={"Authorization": actor},
            ).status_code
            == 422
        )
    harness.now[0] += timedelta(hours=1)
    last = data(
        harness.client.post(
            "/trajectory/cleanup",
            json={"before_days": 7, "cursor": first["next_cursor"]},
            headers={"Authorization": "admin"},
        )
    )
    assert last["cutoff_at"] == first["cutoff_at"]
    assert last["deleted_runs"] == 3 and last["done"]
    for days in [1, 30, 31, 365]:
        assert data(harness.client.post(
            "/trajectory/cleanup", json={"before_days": days}, headers={"Authorization": "admin"},
        ))["deleted_runs"] == 0


def test_trj_query_manual_year_cutoff_keeps_newer_archives(harness):
    older = harness.add_run(age_days=365)
    newer = harness.add_run(age_days=364)
    harness.run = older
    assert snapshot(harness)["nodes"]
    cleaned = data(harness.client.post(
        "/trajectory/cleanup", json={"before_days": 365}, headers={"Authorization": "admin"}
    ))
    assert parse_time(cleaned["cutoff_at"]) == harness.now[0] - timedelta(days=365)
    assert cleaned["done"] and cleaned["deleted_runs"] == 1
    runs = {run["trajectory_id"]: run for run in harness.store.manifest(older.identity)["runs"]}
    assert runs[older.id]["cleanup_reason"] == "manual" and runs[older.id]["file_deleted_at"]
    assert runs[newer.id]["cleanup_reason"] is None
    harness.run = newer
    assert snapshot(harness)["nodes"]


def test_trj_query_age_preserves_records_and_content_until_cleanup(harness):
    view = snapshot(harness)
    body = next(n for n in view["nodes"] if n["kind"] == "tool")["output"]["content_id"]
    assert data(get(harness, "/trajectory/records"))["items"][0]["trajectory_id"]
    previous = harness.store.manifest(harness.run.identity)
    harness.now[0] += timedelta(days=31)
    assert data(get(harness, "/trajectory/conversations/123/contents/" + body))["text"]
    assert data(get(harness, "/trajectory/records"))["items"][0]["trajectory_id"] == harness.run.id
    assert harness.store.manifest(harness.run.identity) == previous
    cleaned = data(harness.client.post(
        "/trajectory/cleanup", json={"before_days": 30}, headers={"Authorization": "admin"}
    ))
    assert cleaned["deleted_runs"] == 1
    assert (
        get(harness, "/trajectory/conversations/123/contents/" + body).status_code
        == 410
    )
    expired = data(get(harness, "/trajectory/records"))
    assert expired["items"][0]["trajectory_id"] is None
    assert expired["summary"]["duration"]["sample_count"] == 0
    harness.catalog.actors.pop("admin")
    assert get(harness, "/trajectory/conversations/123").status_code == 403


@pytest.mark.parametrize(
    "transition", ["age_threshold", "manual_cleanup", "membership_revoked"]
)
def test_trj_query_content_chunk_rechecks_state_after_physical_read(
    harness,
    monkeypatch,
    transition,
):
    from ops.services.trajectory import inspection as service_module

    secret = "私有正文😀" * 4096
    harness.run = harness.add_run(body=secret, age_days=10)
    view = snapshot(harness)
    body = next(node for node in view["nodes"] if node["kind"] == "tool")["output"][
        "content_id"
    ]
    path = "/trajectory/conversations/123/contents/" + body
    first = data(get(harness, path, offset=0, limit=12))
    assert first["text"] and not first["complete"] and first["next_offset"] > 0
    run = next(
        item
        for item in harness.store.manifest(harness.run.identity)["runs"]
        if item["trajectory_id"] == harness.run.id
    )
    expires = parse_time(run["expires_at"])
    read_text = service_module.read_text
    observed = []

    def read_then_transition(*args, **kwargs):
        result = read_text(*args, **kwargs)
        observed.append(result["text"])
        assert result["text"]
        if transition == "age_threshold":
            harness.now[0] = expires
        elif transition == "manual_cleanup":
            removed = harness.store.cleanup(harness.run.identity, before_days=7)
            assert removed["deleted_runs"] == 1 and removed["failed_runs"] == 0
        else:
            harness.catalog.members.remove(("t1", "u1"))
        return result

    monkeypatch.setattr(service_module, "read_text", read_then_transition)
    response = get(harness, path, offset=first["next_offset"], limit=12)
    assert len(observed) == 1
    if transition == "age_threshold":
        assert data(response)["text"] == observed[0]
        assert harness.store.manifest(harness.run.identity)["runs"][-1]["cleanup_reason"] is None
        return
    expected_status, expected_code = (
        (404, "trajectory_not_found")
        if transition == "membership_revoked"
        else (410, "content_expired")
    )
    assert response.status_code == expected_status
    assert response.json() == {"detail": {"code": expected_code}}
    assert observed[0] not in response.text and "text" not in response.json()
    repeated = get(harness, path, offset=first["next_offset"], limit=12)
    assert repeated.status_code == expected_status
    assert len(observed) == 1


def test_trj_query_incremental_parser_memory_and_source_boundaries(
    harness, record_property
):
    import time
    import tracemalloc

    body = '中😀\\"\n' * 400000
    harness.run = harness.add_run(body=body)
    harness.service.seconds = 60
    started = time.monotonic()
    tracemalloc.start()
    try:
        view = snapshot(harness)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    record_property("decoded_body_bytes", len(body.encode()))
    record_property("parser_peak_bytes", peak)
    record_property("cold_snapshot_seconds", time.monotonic() - started)
    assert peak < 32 * 1024 * 1024
    tool = next(n for n in view["nodes"] if n["kind"] == "tool")
    path = "/trajectory/conversations/123/contents/" + tool["output"]["content_id"]
    assert get(harness, path, offset=1).status_code == 422
    assert get(harness, path, offset=len(body.encode()) + 1).status_code == 422
    assert str(harness.root) not in json.dumps(view)
    data(get(harness, "/trajectory/records"))
    assert harness.service.summaries.size <= 32 * 1024 * 1024


def _write_model_batches(harness, *, model_count, batch_size):
    from uuid import uuid4

    run_id = str(uuid4())
    root_id = str(uuid4())
    identity = harness.run.identity
    response_body = 'x' * 19_999 + '中😀\\"\n'
    started = harness.now[0] - timedelta(seconds=2)
    start_ns = int(started.timestamp() * 1_000_000_000)
    model_ids = [str(uuid4()) for _ in range(model_count)]

    def span(index, record_id, **fields):
        attributes = {
            "tenant.id": identity.tenant_id,
            "nexent.owner_user_id": identity.owner_user_id,
            "conversation.id": identity.conversation_id,
            "session.id": identity.conversation_id,
            "nexent.trace_id": identity.conversation_id,
            "nexent.trajectory_id": run_id,
            "nexent.record_id": record_id,
            "openinference.span.kind": "LLM" if index else "AGENT",
            **fields,
        }
        return {
            "traceId": "b" * 32,
            "spanId": f"{index + 1:016x}",
            "name": "Jiuwen model" if index else "Jiuwen root",
            "startTimeUnixNano": str(start_ns + index * 1_000_000),
            "endTimeUnixNano": str(start_ns + (index + 1) * 1_000_000),
            "attributes": [
                {"key": key, "value": {"stringValue": value}}
                for key, value in attributes.items()
            ],
        }

    records = [span(0, root_id)] + [
        span(
            index,
            model_id,
            **{
                "nexent.parent_record_id": root_id,
                "input.value": response_body,
                "output.value": "Internal model output",
                "nexent.provider.response.format": "json",
                "nexent.provider.response.value": response_body,
                "nexent.reasoning.value": response_body,
                "nexent.raw.value": response_body,
                "llm.token_count.prompt": "4",
                "llm.token_count.completion": "2",
            },
        )
        for index, model_id in enumerate(model_ids, 1)
    ]
    offset = 0
    with harness.store.start(
        identity, run_id, str(uuid4()), core_type="jiuwen", started_at=started
    ) as writer:
        for start in range(0, len(records), batch_size):
            spans = records[start : start + batch_size]
            request = {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}
            receipt = writer.append([request], batch_id=str(uuid4()), expected_offset=offset)
            offset = receipt["confirmed_bytes"]
        writer.finish("completed", finished_at=harness.now[0])
    return run_id, root_id, model_ids, response_body, offset


@pytest.mark.parametrize("spill", [False, True], ids=["memory", "temporary-index"])
def test_trj_query_progressive_snapshot_resumes_authorized_batches(harness, monkeypatch, spill):
    from ops.services.trajectory import progressive, span_index

    endpoint = "/trajectory/conversations/123/snapshot"
    run_id, root_id, model_ids, body, size = _write_model_batches(
        harness, model_count=8, batch_size=2
    )
    if spill:
        monkeypatch.setattr(span_index, "MEMORY_SPANS", 1)
    monkeypatch.setattr(progressive, "STEP_BYTES", size // 5)
    params = {"trajectory_id": run_id, "progressive": True, "limit": 3}
    page = data(get(harness, endpoint, **params))
    assert page["preparing"] is True
    resume = page["resume_cursor"]
    assert resume
    continuation = {**params, "resume_cursor": resume}
    for change in (
        {"actor": "su"},
        {"resume_cursor": resume + "x"},
        {"trajectory_id": harness.run.id},
        {"limit": 2},
        {"cursor": resume},
    ):
        rejected = get(harness, endpoint, **{**continuation, **change})
        assert rejected.status_code == 422
        assert root_id not in rejected.text and resume not in rejected.text

    processed = 0
    for _ in range(16):
        if not page.get("preparing"):
            break
        assert set(page) == {"preparing", "processed_bytes", "total_bytes", "resume_cursor"}
        assert page["total_bytes"] == size
        assert processed < page["processed_bytes"] < size
        processed = page["processed_bytes"]
        page = data(get(harness, endpoint, resume_cursor=page["resume_cursor"], **params))
    assert page["snapshot_id"] and page["root_node_id"] == root_id
    snapshot_id = page["snapshot_id"]
    root = page["nodes"][0]
    assert root["model_call_count"] == len(model_ids)
    assert root["usage"]["total"] == len(model_ids) * 6
    assert root["direct_child_count"] == len(model_ids)
    ids = [node["id"] for node in page["nodes"]]
    assert page["next_cursor"]
    for _ in range(len(model_ids)):
        if not page["next_cursor"]:
            break
        page = data(get(harness, endpoint, cursor=page["next_cursor"], **params))
        assert [node["id"] for node in page["context_nodes"]] == [root_id]
        assert all(node["parent_id"] == root_id for node in page["nodes"])
        ids.extend(node["id"] for node in page["nodes"])
    assert page["next_cursor"] is None
    assert ids == [root_id, *model_ids]
    target = {**params, "snapshot_id": snapshot_id, "node_id": model_ids[-1]}
    located = data(get(harness, endpoint, **target))
    assert located["next_cursor"] is None
    assert [node["id"] for node in located["nodes"]] == [model_ids[-1]]
    assert located["nodes"][0]["parent_id"] == root_id
    (ancestor,) = located["context_nodes"]
    assert ancestor["id"] == root_id
    assert ancestor["model_call_count"] == len(model_ids)
    assert ancestor["usage"] == root["usage"]
    denied = get(harness, endpoint, actor="su", **target)
    assert denied.status_code == 422 and model_ids[-1] not in denied.text
    missing = get(harness, endpoint, **{**target, "node_id": "absent"})
    assert missing.status_code == 404 and root_id not in missing.text

    first = page["nodes"][-1]["output"]["content_id"]
    second = located["nodes"][0]["output"]["content_id"]
    prefix = "/trajectory/conversations/123/contents/"
    expected = data(get(harness, prefix + first))
    assert expected["complete"] and expected["text"] == body
    assert expected["next_offset"] == expected["byte_count"] == len(body.encode())
    assert data(get(harness, prefix + second)) == expected
    tail = {"offset": len(body.encode()) - len('中😀\\"\n'.encode()), "limit": 32}
    last = data(get(harness, prefix + second, **tail))
    assert last["complete"] and last["text"] == '中😀\\"\n'
    assert last["offset"] == tail["offset"] and last["next_offset"] == len(body.encode())
    assert data(get(harness, prefix + second, **tail)) == last


def test_trj_query_cold_content_verification_pins_original_range(harness, monkeypatch):
    from ops.api.trajectory import routes as api
    from ops.services.trajectory import progressive
    from ops.services.trajectory.inspection import TrajectoryService

    # Obtain a real snapshot preparation cursor and a separate verified body reference.
    archive = harness.root / "t1/u1/7/123" / f"{harness.run.id}.otlp.jsonl"
    original = archive.read_bytes()
    step = len(original) // 4
    monkeypatch.setattr(progressive, "STEP_BYTES", step)
    pending = snapshot(harness, progressive=True)
    assert pending["preparing"]
    tool = next(n for n in snapshot(harness)["nodes"] if n["kind"] == "tool")
    prefix = "/trajectory/conversations/123/contents/"
    path = prefix + tool["output"]["content_id"]
    params = {"offset": 3, "limit": 6, "progressive": True}
    expected = data(get(harness, path, **params))
    assert expected["offset"] == 3 and expected["next_offset"] == 9
    assert expected["text"] == "具结" and not expected["complete"]

    # A separate mount may expose a different file identity for the same bytes.
    replacement = archive.with_suffix(".new")
    replacement.write_bytes(original)
    replacement.replace(archive)
    cold = TrajectoryService(harness.store, harness.catalog, harness.service.references, max_bytes=step)
    monkeypatch.setattr(api, "get_service", lambda: cold)
    page = data(get(harness, path, **params))
    assert page["preparing"] is True
    resume = {**params, "resume_cursor": page["resume_cursor"]}
    for target, change in (
        (path, {"resume_cursor": pending["resume_cursor"]}),
        (path, {"offset": 0}),
        (path, {"limit": 9}),
        (prefix + tool["input"]["content_id"], {}),
    ):
        rejected = get(harness, target, **{**resume, **change})
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": {"code": "invalid_reference"}}
    processed = 0
    for _ in range(8):
        if not page.get("preparing"):
            break
        assert set(page) == {"preparing", "processed_bytes", "total_bytes", "resume_cursor"}
        assert page["total_bytes"] == len(original)
        assert 0 < page["processed_bytes"] - processed <= step
        processed = page["processed_bytes"]
        page = data(get(harness, path, resume_cursor=page["resume_cursor"], **params))
    assert page == expected
    assert data(get(harness, path, **params)) == expected
    assert archive.read_bytes() == original


def test_trj_query_many_large_bodies_use_bounded_pages(harness, record_property):
    import time

    model_count = 170
    run_id, root_id, model_ids, response_body, offset = _write_model_batches(
        harness, model_count=model_count, batch_size=20
    )
    response_bytes = response_body.encode()
    record_property("archived_bytes", offset)

    endpoint = "/trajectory/conversations/123/snapshot"
    started_read = time.monotonic()
    response = get(harness, endpoint, trajectory_id=run_id, limit=37)
    first = data(response)
    record_property("cold_snapshot_seconds", time.monotonic() - started_read)
    assert len(response.content) <= 8 * 1024 * 1024
    root = first["nodes"][0]
    assert first["root_node_id"] == root["id"] == root_id
    assert root["model_call_count"] == model_count
    assert root["usage"]["total"] == model_count * 6
    ids = [node["id"] for node in first["nodes"]]
    page = first
    assert page["next_cursor"]
    while page["next_cursor"]:
        response = get(
            harness, endpoint, trajectory_id=run_id, limit=37, cursor=page["next_cursor"]
        )
        page = data(response)
        assert len(response.content) <= 8 * 1024 * 1024
        assert [node["id"] for node in page["context_nodes"]] == [root_id]
        assert all(node["parent_id"] == root_id for node in page["nodes"])
        ids.extend(node["id"] for node in page["nodes"])
    assert ids == [root_id, *model_ids]

    reference = page["nodes"][-1]["output"]
    assert reference["availability"] == "available" and not reference["complete"]
    assert reference["byte_count"] == len(response_bytes)
    assert reference["char_count"] == len(response_body)
    assert reference["preview"] == reference["text"]
    assert 0 < len(reference["text"].encode()) <= 16 * 1024
    assert response_body.startswith(reference["text"])
    assert str(harness.root) not in response.text
    path = "/trajectory/conversations/123/contents/" + reference["content_id"]
    assert get(harness, path, actor="admin2").status_code == 422
    first_chunk = data(get(harness, path, limit=20_000))
    assert first_chunk["next_offset"] == 19_999 and not first_chunk["complete"]
    last_chunk = data(
        get(harness, path, offset=first_chunk["next_offset"], limit=20_000)
    )
    assert last_chunk["next_offset"] == len(response_bytes) and last_chunk["complete"]
    assert (first_chunk["text"] + last_chunk["text"]).encode() == response_bytes


def test_trj_query_unarchived_partial_missing_and_snapshot_cleanup(harness):
    from uuid import uuid4

    harness.add_conversation("127")
    identity = type(harness.run.identity)("t1", "u1", "127", "7")
    run = str(uuid4())
    writer = harness.store.start(identity, run, str(uuid4()), core_type="smolagents")
    try:
        assert (
            get(
                harness, "/trajectory/conversations/127/snapshot", trajectory_id=run
            ).status_code
            == 409
        )
        conversation = data(get(harness, "/trajectory/conversations/127"))
        assert conversation["active_execution_count"] == 1
        assert conversation["availability"] == "unarchived"
        assert not conversation["coverage"]["complete"]
        assert "unarchived" in conversation["coverage"]["reasons"]
        pending = data(get(harness, "/trajectory/records", conversation_id="127"))
        assert pending["total"] == 1
        assert pending["items"][0]["trajectory_id"] is None
        assert pending["items"][0]["availability"] == "unarchived"
        assert pending["summary"]["duration"]["sample_count"] == 0
        assert pending["summary"]["ttft"]["sample_count"] == 0
        assert not pending["summary"]["coverage"]["complete"]
    finally:
        writer.close()
    harness.store.recover(identity, run)
    refreshed = data(get(harness, "/trajectory/records", conversation_id="127"))
    assert refreshed["items"][0]["trajectory_id"] == run
    assert refreshed["items"][0]["availability"] == "partial"
    partial = data(
        get(harness, "/trajectory/conversations/127/snapshot", trajectory_id=run)
    )
    assert not partial["coverage"]["complete"] and partial["nodes"] == []
    initial = snapshot(harness)
    harness.add_run(age_days=10)
    data(
        harness.client.post(
            "/trajectory/cleanup",
            json={"before_days": 7},
            headers={"Authorization": "admin"},
        )
    )
    assert (
        get(
            harness,
            "/trajectory/conversations/123/snapshot",
            trajectory_id=harness.run.id,
            snapshot_id=initial["snapshot_id"],
        ).status_code
        == 409
    )
    with harness.store._session(harness.run.identity) as folder:
        os.unlink(harness.run.id + ".otlp.jsonl", dir_fd=folder.fd)
    missing = get(
        harness, "/trajectory/conversations/123/snapshot", trajectory_id=harness.run.id
    )
    assert (
        missing.status_code == 503
        and missing.json()["detail"]["code"] == "trajectory_corrupt"
    )


def test_trj_query_source_fallback_namespace_and_absent_reasoning(harness):
    harness.run = harness.add_run(legacy=True)
    view = snapshot(harness)
    assert view["root_node_id"].startswith("otel:" + ("a" * 32) + ":")
    assert all(n["id"].startswith("otel:") for n in view["nodes"])
    assert all(n["reasoning"]["availability"] == "not_returned" for n in view["nodes"])
    assert all(n["reasoning"]["text"] is None for n in view["nodes"])


def test_trj_query_managed_lane_capacity_rejection(harness):
    import threading

    from nexent.core.concurrency import (
        ManagedTaskSpec,
        ThreadCapacityExceeded,
        ThreadQueueTimedOut,
    )

    manager = harness.app.state.thread_manager
    release = threading.Event()
    executions = []
    try:
        for index in range(4):
            try:
                executions.append(
                    manager.submit(
                        "trajectory-read",
                        ManagedTaskSpec("fixture-block-" + str(index), "query-case"),
                        release.wait,
                        10,
                    )
                )
            except ThreadCapacityExceeded:
                break
        response = get(harness, "/trajectory/records")
        assert response.status_code == 503
        assert (
            response.json()["detail"]["code"] == "query_busy"
            and response.headers["retry-after"] == "2"
        )
    finally:
        release.set()
        for execution in executions:
            try:
                execution.future.result(timeout=3)
            except ThreadQueueTimedOut:
                pass


def test_trj_query_unauthorized_identity_is_401_and_private(harness, monkeypatch):
    from contracts.errors.exceptions import UnauthorizedError
    from ops.api.trajectory import routes as api

    def denied(_):
        raise UnauthorizedError("Internal credential reason must remain private")

    monkeypatch.setattr(api, "get_current_user_context", denied)
    response = get(harness, "/trajectory/records")
    assert response.status_code == 401
    assert response.json() == {"detail": {"code": "unauthenticated"}}


@pytest.mark.parametrize("roles,allowed", [
    (("OPS",), True), (("SU",), True), (("ADMIN", "OPS"), True),
    (("DEV", "OPS"), True), (("ADMIN",), False), (("USER",), False),
    ((), False), (("SU", "OPS"), False),
])
def test_trj_query_effective_operations_roles(harness, monkeypatch, roles, allowed):
    from ops.api.trajectory import routes as api

    actor = "su" if roles == ("SU",) else "admin"
    monkeypatch.setattr(api, "get_current_user_context", lambda _: (actor, "t1", roles))
    response = get(harness, "/trajectory/conversations/123/snapshot", trajectory_id=harness.run.id)
    if allowed:
        assert data(response)["nodes"]
        if roles != ("SU",):
            assert get(harness, "/trajectory/conversations/123", tenant_id="t2").status_code == 404
        harness.catalog.actors.pop(actor)
        assert get(harness, "/trajectory/conversations/123").status_code == 403
    else:
        assert response.status_code == 403
        assert response.json() == {"detail": {"code": "administrator_required"}}


def test_trj_query_su_all_routes_use_platform_identity_recheck(harness, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from ops.db.trajectory import catalog as database
    from ops.services.trajectory import cleanup_schedule as settings
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.orm import Session

    active = [True]
    statements = []

    @contextmanager
    def session_scope():
        with Session() as session:
            yield session

    def lookup(query):
        statement = query.statement.compile(dialect=postgresql.dialect())
        statements.append(str(statement))
        # The controlled PG membership belongs to t2; the authenticated context is t1.
        tenant = statement.params.get("tenant_id_1")
        user = statement.params["user_id_1"]
        member_tenant = "t2" if user == "su" else "t1"
        return (user,) if active[0] and tenant in (None, member_tenant) else None

    monkeypatch.setattr(database, "_session", session_scope)
    monkeypatch.setattr("sqlalchemy.orm.Query.first", lookup)
    monkeypatch.setattr(harness.catalog, "actor_active", database.TrajectoryCatalog().actor_active)
    monkeypatch.setattr(settings, "TrajectoryCatalog", lambda: harness.catalog)
    policy = {"enabled": False, "retention_days": 30}
    repository = SimpleNamespace(
        read=lambda tenant: dict(policy),
        save=lambda tenant, value, actor: policy.update(value),
    )
    monkeypatch.setattr(settings, "CleanupScheduleRepository", lambda: repository)

    harness.add_conversation("124", tenant="t2", owner="u2")
    remote = harness.add_run("124")
    assert data(get(harness, "/trajectory/records", actor="su"))["total"] == 2
    assert data(get(harness, "/trajectory/conversations/124/snapshot", actor="su", tenant_id="t2", trajectory_id=remote.id))["nodes"]
    assert get(harness, "/trajectory/conversations/124", actor="admin").status_code == 404
    for facet in ("tenants", "users", "agents", "conversations", "models"):
        assert data(get(harness, "/trajectory/records", actor="su", facet=facet))["items"]
    assert data(get(harness, "/trajectory/conversations/123", actor="su"))["executions"]
    view = data(get(harness, "/trajectory/conversations/123/snapshot", actor="su", trajectory_id=harness.run.id))
    content_id = next(node for node in view["nodes"] if node["kind"] == "tool")["output"]["content_id"]
    content_path = "/trajectory/conversations/123/contents/" + content_id
    assert data(get(harness, content_path, actor="su"))["text"]
    for suffix in ("", "/agent:7/conversations"):
        assert data(get(harness, "/conversation/agent_groups" + suffix, actor="su", view="trajectory", target_user_id="u1"))["items"]
    path = "/trajectory/cleanup/schedule"
    assert data(get(harness, path, actor="su", tenant_id="t2"))["tenant_id"] == "t2"
    saved = harness.client.put(path, json={"tenant_id": "t2", "enabled": True, "retention_days": 7}, headers={"Authorization": "su"})
    assert data(saved)["retention_days"] == 7
    cleaned = harness.client.post("/trajectory/cleanup", json={"before_days": 30, "tenant_id": "t1"}, headers={"Authorization": "su"})
    assert data(cleaned)["done"] is True
    assert statements and all("user_account_t.user_roles" in sql for sql in statements)
    active[0] = False
    assert get(harness, content_path, actor="su").status_code == 403
    assert get(harness, path, actor="su", tenant_id="t2").status_code == 403
    assert get(harness, "/trajectory/records", actor="user").status_code == 403


def test_trj_query_private_validation_under_api_root(harness):
    harness.app.root_path = "/api"
    response = get(
        harness,
        "/trajectory/conversations/123/snapshot",
        trajectory_id=harness.run.id,
        limit=501,
    )
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "invalid_parameters"}}


@pytest.mark.parametrize("view", ["conversation", "execution"])
def test_trj_query_unarchived_filter_reaches_pg_without_opening_files(harness, monkeypatch, view):
    from unittest.mock import Mock

    catalog = Mock()
    catalog.list_records.return_value = ([], 0)
    catalog.statistics.return_value = {"complete": False}
    harness.service.execution_catalog = catalog

    def forbidden(*args, **kwargs):
        raise AssertionError("Unarchived list query attempted a filesystem read")

    monkeypatch.setattr(harness.service.archive, "manifest", forbidden)
    monkeypatch.setattr(harness.service, "load", forbidden)
    result = data(get(harness, "/trajectory/records", view=view, status="unarchived"))
    assert result["total"] == 0 and result["items"] == []
    assert catalog.list_records.call_args.args[1]["status"] == "unarchived"
    assert catalog.list_records.call_args.kwargs["view"] == view
    assert catalog.list_records.call_args.args[0] == ["t1"]
    invalid = get(harness, "/trajectory/records", view=view, status="unarchive")
    assert invalid.status_code == 422
    assert invalid.json() == {"detail": {"code": "invalid_parameters"}}
    catalog.list_records.assert_called_once()


@pytest.mark.parametrize("missing_input", [False, True])
@pytest.mark.parametrize("builtin", [False, True])
@pytest.mark.parametrize("cancelled", [False, True])
def test_trj_query_pg_list_reads_each_page_without_opening_archives(harness, monkeypatch, missing_input, builtin, cancelled):
    """Controlled PG results cross the real HTTP boundary; detail still opens the actual archive."""
    from datetime import UTC, datetime
    from decimal import Decimal
    from unittest.mock import Mock

    from ops.db.trajectory.queries import ExecutionCatalog
    from ops.services.trajectory.projection import execution_values

    if cancelled:
        harness.run = harness.add_run(status="cancelled")
    original_manifest = harness.service.archive.manifest
    original_load = harness.service.load
    row = harness.catalog.resolve(["t1"], "123")
    meta = original_manifest(row)
    archived_ids = [run["trajectory_id"] for run in meta["runs"]]
    from ops.services.trajectory.access import Actor

    nodes, root, _ = harness.service.load(
        Actor("admin", "t1", "OPS"), row, harness.run.id, harness.service.budget()
    )
    run = next(run for run in meta["runs"] if run["trajectory_id"] == harness.run.id)
    values = execution_values("123", run, nodes, root)
    assert values["status"] == ("cancelled" if cancelled else "success")
    projected = ExecutionCatalog._dto(
        {
            **row,
            **values,
            "runs": [
                {
                    "id": harness.run.id,
                    "status": values["status"],
                    "turn": 1,
                    "matches": True,
                }
            ],
            "execution_count": 1,
            "matching_execution_count": 1,
            "cumulative_duration_ms": values["duration_ms"],
            "cumulative_input_tokens": None if missing_input else Decimal(values["input_tokens"]),
            "cumulative_output_tokens": Decimal(0),
            "cumulative_total_tokens": None if missing_input else Decimal(values["input_tokens"]),
        },
        "conversation",
    )
    summary = {
        "complete": True,
        "conversation_count": 9,
        "computed_at": datetime.now(UTC).isoformat(),
        "scope_type": "tenant",
        "scope_id": "t1",
        "computed_revision": 3,
        "source_revision": 4,
    }
    catalog = Mock()
    catalog.list_records.side_effect = lambda *args, offset=0, **kwargs: (
        [] if offset else [projected], 1
    )
    harness.catalog.builtin_ids = {"7"} if builtin else set()
    catalog.statistics.return_value = summary
    catalog.facets.return_value = [{"id": "m", "name": "model", "tenant_id": "t1"}]
    harness.service.execution_catalog = catalog

    # These private archives have no chat message rows in the controlled catalog.
    monkeypatch.setattr("ops.db.trajectory.replies.execution_sources", lambda *_: {})

    def forbidden(*args, **kwargs):
        raise AssertionError("List attempted a filesystem read")

    monkeypatch.setattr(harness.service.archive, "manifest", forbidden)
    monkeypatch.setattr(harness.service, "load", forbidden)
    first = data(
        get(
            harness,
            "/trajectory/records",
            view="conversation",
            id_query="123",
            status=values["status"],
            page_size=1,
        )
    )
    assert first["items"][0]["conversation_id"] == "123" and first["summary"] == summary
    assert first["items"][0]["status"] == values["status"]
    assert first["items"][0]["trajectory_id"] == harness.run.id
    assert first["items"][0]["availability"] == "available"
    assert "query_id" not in first and first.get("as_of")
    assert first["items"][0]["root_agent_version_no"] == (1 if builtin else values["agent_version_no"])
    usage = first["items"][0]["usage"]
    assert usage == {
        "input": None if missing_input else values["input_tokens"],
        "output": 0,
        "total": None if missing_input else values["input_tokens"],
        "complete": not missing_input,
    }
    assert all(value is None or type(value) is int for key, value in usage.items() if key != "complete")
    catalog.list_records.assert_called_once()
    second = data(
        get(
            harness,
            "/trajectory/records",
            view="conversation",
            id_query="123",
            status=values["status"],
            page=2,
            query_id="expired-reference" * 10,
            page_size=1,
        )
    )
    assert (
        second["total"] == 1 and second["items"] == [] and second["summary"] == summary
    )
    assert "query_id" not in second and catalog.list_records.call_count == 2
    filtered = data(
        get(harness, "/trajectory/records", view="conversation", model="absent")
    )
    assert filtered["summary"] == summary
    assert (
        data(get(harness, "/trajectory/records", facet="models"))["items"][0]["id"]
        == "m"
    )
    monkeypatch.setattr(harness.service.archive, "manifest", original_manifest)
    monkeypatch.setattr(harness.service, "load", original_load)
    detail = data(get(harness, "/trajectory/conversations/123", query_id="expired-reference"))
    assert [run["trajectory_id"] for run in detail["executions"]] == archived_ids
    catalog.validate.side_effect = QueryError("snapshot_reset", 409)
    assert (
        get(
            harness,
            "/trajectory/records",
            view="conversation",
            id_query="123",
            status=values["status"],
            query_id="expired-reference",
        ).status_code
        == 409
    )
    detail = data(
        get(harness, "/trajectory/conversations/123")
    )
    assert [run["trajectory_id"] for run in detail["executions"]] == archived_ids
    assert snapshot(harness)["nodes"]


def test_trj_query_pg_detail_opens_current_manifest_and_keeps_its_own_snapshot(harness, monkeypatch):
    from unittest.mock import Mock

    from ops.db.trajectory.queries import ExecutionCatalog

    row = harness.add_conversation("127")
    detail_path = "/trajectory/conversations/127"
    records_path = "/trajectory/records"
    catalog = Mock()
    catalog.statistics.return_value = {}
    harness.service.execution_catalog = catalog

    # These private archives have no chat message rows in the controlled catalog.
    monkeypatch.setattr("ops.db.trajectory.replies.execution_sources", lambda *_: {})

    def list_summary(run_id, status):
        return ExecutionCatalog._dto(
            {
                **row,
                "trajectory_id": run_id,
                "status": status,
                "agent_version_no": 1,
                "models": [],
                "started_at": None,
                "finished_at": None,
                "duration_ms": None,
                "runs": [{"id": run_id, "status": status, "turn": 1, "matches": True}],
                "execution_count": 1,
                "matching_execution_count": 1,
            },
            "conversation",
        )

    def read_before_publication(run_id):
        catalog.list_records.return_value = ([list_summary(run_id, "unarchived")], 1)
        original = data(get(harness, records_path, view="conversation", id_query="127"))
        assert original["items"][0]["availability"] == "unarchived"
        assert "query_id" not in original
        pending = data(get(harness, detail_path, limit=1))
        assert pending["availability"] == "unarchived" and pending["executions"] == []

    run = harness.add_run("127", before_publish=read_before_publication)
    detail = data(get(harness, detail_path, query_id="old-reference", limit=1))
    assert detail["availability"] == "available"
    execution, = detail["executions"]
    assert execution["trajectory_id"] == run.id
    snapshot_data = data(get(harness, f"{detail_path}/snapshot", trajectory_id=execution["trajectory_id"]))
    assert snapshot_data["root_node_id"] == run.root
    assert any(node["id"] == run.root for node in snapshot_data["nodes"])
    catalog.list_records.assert_called_once()

    later = harness.add_run("127")
    frozen = data(get(harness, detail_path, snapshot_id=detail["snapshot_id"]))
    assert [execution["trajectory_id"] for execution in frozen["executions"]] == [run.id]
    fresh = data(get(harness, detail_path))
    assert [execution["trajectory_id"] for execution in fresh["executions"]] == [run.id, later.id]


@pytest.mark.parametrize("view", ["conversation", "execution"])
def test_trj_query_pg_paginates_before_enriching_matches(harness, monkeypatch, view):
    from unittest.mock import Mock

    directory = harness.service.catalog
    names = Mock(return_value={"t2": "Tenant two"})
    agent_names = Mock(return_value={("t2", "8"): "Page Agent"})
    builtin_ids = Mock(return_value={("t2", "8")})
    monkeypatch.setattr(directory, "names", names)
    monkeypatch.setattr(directory, "agent_names", agent_names)
    monkeypatch.setattr(directory, "builtin_agent_ids", builtin_ids)
    row = {
        "tenant_id": "t2",
        "user_id": "u2",
        "conversation_id": "500",
        "root_agent_id": "8",
        "root_agent_version_no": 3,
        "usage": {"total": 0},
        "_runs": [],
    }
    search = {
        "view": view,
        "model": ["fixture-model", "model,b"],
        "status": ["error", "cancelled"],
        "sort_by": "total_tokens",
        "sort_order": "asc",
        "page_size": 1,
    }
    total = 12_001
    catalog = Mock()
    catalog.statistics.return_value = {"conversation_count": 40}

    def read_page(*args, **kwargs):
        # The baseline requests the whole result before it applies pagination.
        if "offset" not in kwargs:
            return [row]
        return ([row], total) if kwargs["offset"] == 1 else ([], total)

    catalog.list_records.side_effect = read_page
    harness.service.execution_catalog = catalog

    result = data(get(harness, "/trajectory/records", actor="su", page=2, **search))
    assert result["total"] == total and result["page"] == 2 and result["page_size"] == 1
    assert result["summary"] == catalog.statistics.return_value
    item, = result["items"]
    assert item["conversation_id"] == "500" and item["tenant_name"] == "Tenant two"
    assert item["root_agent_name"] == "Page Agent" and item["root_agent_version_no"] == 1
    assert item["usage"] == {"total": 0} and "_runs" not in item
    tenants, filters = catalog.list_records.call_args.args
    assert tenants == ["t1", "t2"] and filters["model"] == search["model"]
    assert filters["status"] == search["status"]
    assert catalog.list_records.call_args.kwargs == {
        "view": view, "limit": 1, "offset": 1, "sort_by": "total_tokens", "sort_order": "asc",
    }
    names.assert_called_once_with(["t2"])
    agent_names.assert_called_once_with(["t2"], {"8"})
    builtin_ids.assert_called_once_with(["t2"], {"8"})
    catalog.validate.assert_called_once_with(["t2"], [row])

    tail = data(get(harness, "/trajectory/records", actor="su", page=13_001, **search))
    assert tail["total"] == total and tail["items"] == []
    assert catalog.list_records.call_args.kwargs["offset"] == 13_000
    assert names.call_count == agent_names.call_count == builtin_ids.call_count == 1
    forbidden = get(harness, "/trajectory/records", tenant_id="t2", **search)
    assert forbidden.status_code == 404 and catalog.list_records.call_count == 2


def test_trj_query_tenant_cleanup_schedule_persists_and_rejects_other_scopes(harness, monkeypatch):
    from types import SimpleNamespace

    from ops.services.trajectory import cleanup_schedule as settings

    values = {}
    repository = SimpleNamespace(
        read=lambda tenant: values.get(tenant),
        save=lambda tenant, policy, actor: values.update({tenant: policy}),
    )
    monkeypatch.setattr(settings, "CleanupScheduleRepository", lambda: repository)
    monkeypatch.setattr(settings, "TrajectoryCatalog", lambda: harness.catalog)
    monkeypatch.setattr(settings.config, "TRAJECTORY_CLEANUP_ENABLED", True)
    monkeypatch.setattr(settings.config, "TRAJECTORY_RETENTION_DAYS", 30)
    # Settings must remain available even when the trajectory file mount is unavailable.
    from ops.api.trajectory import routes as api
    monkeypatch.setattr(api, "get_service", lambda: (_ for _ in ()).throw(OSError("unmounted")))
    path = "/trajectory/cleanup/schedule"
    assert data(get(harness, path)) == {
        "tenant_id": "t1", "enabled": True, "retention_days": 30,
        "cleanup_time": "00:00", "timezone": "Asia/Shanghai",
    }
    for actor, tenant, enabled, days in [("admin", "t1", True, 1), ("su", "t2", False, 30), ("su", "t2", False, 365)]:
        policy = {"enabled": enabled, "retention_days": days}
        saved = harness.client.put(path, json={"tenant_id": tenant, **policy}, headers={"Authorization": actor})
        assert data(saved) == {"tenant_id": tenant, **policy, "cleanup_time": "00:00", "timezone": "Asia/Shanghai"}
        assert saved.headers["cache-control"] == "private,no-store"
        assert data(get(harness, path, actor=actor, tenant_id=tenant)) == data(saved)
    expected = {"t1": {"enabled": True, "retention_days": 1}, "t2": {"enabled": False, "retention_days": 365}}
    assert values == expected
    policy = {"enabled": True, "retention_days": 7}
    assert get(harness, path, actor="admin", tenant_id="t2").status_code == 404
    assert harness.client.put(path, json={"tenant_id": "t2", **policy}, headers={"Authorization": "admin"}).status_code == 404
    assert get(harness, path, actor="user").status_code == 403
    assert harness.client.put(path, json=policy, headers={"Authorization": "user"}).status_code == 403
    for field, invalid_values in [("retention_days", [0, 366, 1.5, "7", True]), ("enabled", [1, "true", None])]:
        for value in invalid_values:
            invalid = harness.client.put(path, json={**policy, field: value}, headers={"Authorization": "admin"})
            assert invalid.status_code == 422 and invalid.headers["cache-control"] == "private,no-store"
    assert harness.client.put(path, json={**policy, "interval_seconds": 120}, headers={"Authorization": "admin"}).status_code == 422
    assert values == expected
    repository.save = lambda *args: (_ for _ in ()).throw(ConnectionError("private PG details"))
    unavailable = harness.client.put(path, json=policy, headers={"Authorization": "admin"})
    assert unavailable.status_code == 503 and "private PG details" not in unavailable.text
    assert values == expected
    harness.catalog.actors.pop("admin")
    assert get(harness, path).status_code == 403


@pytest.mark.parametrize("version", [0, 4])
def test_trj_query_builtin_versions_preserve_archived_values(harness, version):
    harness.run = harness.add_run(agent_version=version)
    harness.catalog.builtin_ids = {"7"}
    before = {str(path): path.read_bytes() for path in harness.root.rglob("*.otlp.jsonl")}
    listing = data(get(harness, "/trajectory/records"))
    assert all(row["root_agent_version_no"] == 1 for row in listing["items"])
    execution = data(get(harness, "/trajectory/conversations/123"))
    assert all(row["root_agent_version_no"] == 1 for row in execution["executions"])
    nodes = snapshot(harness)["nodes"]
    root = next(node for node in nodes if node["id"] == harness.run.root)
    child = next(node for node in nodes if node["id"] == harness.run.sub)
    assert root["agent_version_no"] == 1 and root["agent_version_name"] == "V1"
    assert child["agent_version_no"] == 0
    assert all(node["agent_version_no"] is None for node in nodes if node["kind"] != "agent")
    assert before == {str(path): path.read_bytes() for path in harness.root.rglob("*.otlp.jsonl")}


def test_trj_query_phase_nodes_retain_hierarchy_time_and_bodies_without_counting_calls(harness):
    run = harness.add_run(duration=3000, phases=True)
    result = data(get(harness, "/trajectory/conversations/123/snapshot", trajectory_id=run.id))
    nodes = result["nodes"]
    root = next(n for n in nodes if n["id"] == run.root)
    phases = {n["name"]: n for n in nodes if n["kind"] == "phase"}
    assert set(phases) == {"agent.prepare", "memory.presearch", "agent.sandbox.warmup"}
    assert phases["memory.presearch"]["parent_id"] == phases["agent.prepare"]["id"]
    assert phases["agent.prepare"]["parent_id"] == phases["agent.sandbox.warmup"]["parent_id"] == root["id"]
    assert phases["memory.presearch"]["status"] == "failed"
    for phase in phases.values():
        assert phase["started_at"] and phase["finished_at"] and phase["duration_ms"] == 3000
        assert phase["usage"] is None and phase["ttft_ms"] is None and phase["throughput"] is None
        assert phase["agent_version_no"] is None
        assert "记忆查询" in phase["input"]["text"]
        assert phase["output"]["text"] == '{"ready":true}'
    assert root["model_call_count"] == 2 and root["tool_call_count"] == 1
    assert root["usage"]["total"] == 50


@pytest.mark.parametrize("pg", [False, True])
@pytest.mark.parametrize("invalid_only", [False, True])
def test_trj_query_tenant_facets_exclude_empty_members(
    harness, monkeypatch, pg, invalid_only
):
    from contextlib import contextmanager
    from unittest.mock import Mock

    from ops.db.trajectory import catalog as database
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={
            "schema_translate_map": {database.UserTenant.__table__.schema: None}
        },
    )
    try:
        # Execute the actual catalog ORM against owned membership rows, without a live PG dependency.
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE user_tenant_t (tenant_id VARCHAR(100), delete_flag VARCHAR(1))"
                )
            )
            rows = [(None, "N"), ("", "N"), ("   ", "N")] * 350 + [("deleted", "Y")]
            if not invalid_only:
                rows += [("t1", "N"), ("t1", "N"), ("t2", "N")]
            connection.execute(
                text(
                    "INSERT INTO user_tenant_t (tenant_id,delete_flag) VALUES (:tenant,:deleted)"
                ),
                [{"tenant": tenant, "deleted": deleted} for tenant, deleted in rows],
            )

        @contextmanager
        def scoped():
            with Session(engine) as session:
                yield session

        monkeypatch.setattr(database, "_session", scoped)
        monkeypatch.setattr(
            harness.catalog, "tenants", database.TrajectoryCatalog().tenants
        )
        monkeypatch.setattr(
            harness.catalog, "names", lambda tenants: {"t1": "Tenant t1"}
        )
        if pg:
            harness.service.execution_catalog = Mock()
        first = data(
            get(harness, "/trajectory/records", actor="su", facet="tenants", limit=1)
        )
        if invalid_only:
            assert first == {"items": [], "next_cursor": None}
            return
        assert [item["id"] for item in first["items"]] == ["t1"]
        assert first["items"][0]["name"] == "Tenant t1"
        assert first["next_cursor"]
        second = data(
            get(
                harness,
                "/trajectory/records",
                actor="su",
                facet="tenants",
                limit=1,
                cursor=first["next_cursor"],
            )
        )
        assert [item["id"] for item in second["items"]] == ["t2"]
        assert second["next_cursor"] is None
        assert all(
            item["tenant_id"] == item["id"] for item in first["items"] + second["items"]
        )
        matched = data(
            get(
                harness,
                "/trajectory/records",
                actor="su",
                facet="tenants",
                search="Tenant t1",
            )
        )
        assert [item["id"] for item in matched["items"]] == ["t1"]
        scoped_options = data(get(harness, "/trajectory/records", facet="tenants"))
        assert [item["id"] for item in scoped_options["items"]] == ["t1"]
    finally:
        connection_record = engine.pool.connection
        engine.dispose()
        assert connection_record.dbapi_connection is None


@pytest.mark.parametrize("sandbox", [False, True])
@pytest.mark.parametrize("generated", [False, True])
@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize("legacy_output", [False, True])
def test_trj_query_code_tree_keeps_sources_bodies_and_paged_ancestry(
    harness, sandbox, generated, failed, legacy_output
):
    from uuid import uuid4

    identity = harness.run.identity
    run = str(uuid4())
    ids = {
        name: str(uuid4())
        for name in ("root", "python", "sandbox", "code", "read", "model")
    }
    entries = [
        ("root", None, "AGENT", "Root"),
        ("python", "root", "TOOL", "python_interpreter"),
        ("code", "python", "CHAIN", "code.execute"),
        ("model", "root", "LLM", "model"),
    ]
    if sandbox:
        entries.append(("sandbox", "python", "CHAIN", "agent.sandbox.initialize"))
    if not generated:
        entries.append(("read", "code", "TOOL", "read_skill_md"))
    start = harness.now[0] - timedelta(seconds=2)
    nanos = int(start.timestamp() * 1e9)
    spans = []
    legacy = legacy_output and generated and not failed
    wrapper_output = json.dumps({"output": {"result": 42}, "logs": '中文😀\\"\n' * 3000}, ensure_ascii=False)
    for index, (key, parent, kind, name) in enumerate(entries, start=1):
        attrs = {
            "tenant.id": identity.tenant_id,
            "nexent.owner_user_id": identity.owner_user_id,
            "conversation.id": "123",
            "session.id": "123",
            "nexent.trace_id": "123",
            "nexent.trajectory_id": run,
            "nexent.record_id": ids[key],
            "openinference.span.kind": kind,
            "input.value": f"{key} input",
            "output.value": f"{key} output",
        }
        if parent:
            attrs["nexent.parent_record_id"] = ids[parent]
        if kind == "TOOL":
            attrs["tool.name"] = name
        if kind == "CHAIN":
            attrs["nexent.node.kind"] = "phase"
        if kind == "LLM":
            attrs.update(
                {
                    "llm.model_name": "model",
                    "llm.token_count.prompt": 2,
                    "llm.token_count.completion": 3,
                }
            )
        if key == "code":
            attrs["nexent.duration_ms"] = 125
            if failed:
                attrs["nexent.business_status"] = "failed"
            if legacy:
                attrs.pop("output.value")
        if key == "python" and legacy:
            attrs["output.value"] = wrapper_output
        spans.append(
            {
                "traceId": "b" * 32,
                "spanId": f"{index:016x}",
                "name": name,
                "startTimeUnixNano": str(nanos),
                "endTimeUnixNano": str(nanos + 1000000000),
                "status": {"code": 2 if key == "code" and failed else 1},
                "attributes": [
                    {
                        "key": k,
                        "value": {"intValue": str(v)}
                        if type(v) is int
                        else {"stringValue": v},
                    }
                    for k, v in attrs.items()
                ],
            }
        )
    with harness.store.start(
        identity, run, str(uuid4()), core_type="smolagents", started_at=start
    ) as writer:
        writer.append(
            [{"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}],
            batch_id=str(uuid4()),
            expected_offset=0,
        )
        writer.finish(
            "failed" if failed else "completed",
            finished_at=start + timedelta(seconds=1),
        )
    indexed_nodes, cursor = {}, None
    while True:
        result = data(
            get(
                harness,
                "/trajectory/conversations/123/snapshot",
                trajectory_id=run,
                limit=1,
                **({"cursor": cursor} if cursor else {}),
            )
        )
        context = {n["id"] for n in result["context_nodes"] + result["nodes"]}
        for node in result["nodes"]:
            assert node["id"] not in indexed_nodes
            assert node["parent_id"] is None or node["parent_id"] in context
            indexed_nodes[node["id"]] = node
        cursor = result["next_cursor"]
        if not cursor:
            break
    root = indexed_nodes[ids["root"]]
    assert root["usage"]["total"] == 5 and root["model_call_count"] == 1
    assert root["tool_call_count"] == (1 if generated else 2)
    assert (ids["python"] in indexed_nodes) == (sandbox or failed)
    assert (ids["code"] in indexed_nodes) == (generated or failed)
    if not failed and not sandbox:
        located = data(get(harness, "/trajectory/conversations/123/snapshot",
                           trajectory_id=run, node_id=ids["python"], limit=1))
        wrapper, = located["nodes"]
        assert wrapper["id"] == ids["python"] and wrapper["source"]["span_id"] == "0000000000000002"
        assert ids["root"] in {n["id"] for n in located["context_nodes"]}
        assert wrapper["input"]["text"] == "python input"
    selected = indexed_nodes[ids["code" if generated or failed else "read"]]
    assert selected["parent_id"] == ids["python" if sandbox or failed else "root"]
    assert selected["duration_ms"] == (125 if generated or failed else 1000)
    assert selected["status"] == ("failed" if failed else "completed")
    if failed and not generated:
        assert indexed_nodes[ids["read"]]["parent_id"] == ids["code"]
    for slot in ("input", "output"):
        expected = wrapper_output if legacy and slot == "output" else (
            ("code" if generated or failed else "read") + " " + slot
        )
        pieces, offset = [], 0
        while True:
            chunk = data(get(
                harness, "/trajectory/conversations/123/contents/" + selected[slot]["content_id"],
                offset=offset, limit=8192,
            ))
            pieces.append(chunk["text"])
            assert chunk["next_offset"] > offset
            offset = chunk["next_offset"]
            if chunk["complete"]:
                break
        assert "".join(pieces) == expected
        assert selected[slot]["text"] == expected[:len(selected[slot]["text"])]
        if legacy and slot == "output":
            assert not selected[slot]["complete"] and len(pieces) > 1
    expected_span = next(
        s
        for s in spans
        if any(
            a["key"] == "nexent.record_id"
            and a["value"].get("stringValue") == selected["id"]
            for a in s["attributes"]
        )
    )
    assert selected["source"]["span_id"] == expected_span["spanId"]
    assert selected["source"]["trace_id"] == "b" * 32


def test_trj_query_su_syncs_schedule_for_all_tenants_with_explicit_scope(harness, monkeypatch):
    from types import SimpleNamespace

    from ops.services.trajectory import cleanup_schedule as settings

    values = {"t1": {"enabled": True, "retention_days": 1}, "t2": {"enabled": False, "retention_days": 30}}
    repository = SimpleNamespace(
        read=lambda tenant: values.get(tenant),
        read_all=lambda: dict(values),
        save_many=lambda tenants, policy, actor: values.update({tenant: dict(policy) for tenant in tenants}),
    )
    monkeypatch.setattr(settings, "CleanupScheduleRepository", lambda: repository)
    monkeypatch.setattr(settings, "TrajectoryCatalog", lambda: harness.catalog)
    path = "/trajectory/cleanup/schedule"
    original = dict(values)
    mixed = data(get(harness, path, actor="su", all_tenants="true"))
    assert mixed["mixed"] and mixed["tenant_count"] == 2 and mixed["tenant_id"] is None
    payload = {"all_tenants": True, "enabled": True, "retention_days": 7}
    for actor in ("admin", "user"):
        assert get(harness, path, actor=actor, all_tenants="true").status_code == 403
        assert harness.client.put(path, json=payload, headers={"Authorization": actor}).status_code == 403
    assert values == original
    assert get(harness, path, actor="su", all_tenants="true", tenant_id="t1").status_code == 422
    assert harness.client.put(path, json={**payload, "tenant_id": "t1"}, headers={"Authorization": "su"}).status_code == 422
    saved = harness.client.put(path, json=payload, headers={"Authorization": "su"})
    result = data(saved)
    assert saved.headers["cache-control"] == "private,no-store"
    assert result["tenant_count"] == 2 and result["all_tenants"] and not result["mixed"]
    assert values == {tenant: {"enabled": True, "retention_days": 7} for tenant in ("t1", "t2")}
    assert data(get(harness, path, actor="su", all_tenants="true")) == result
    assert data(get(harness, path))["retention_days"] == 7
    repository.save_many = lambda *args: (_ for _ in ()).throw(ConnectionError("private details"))
    unavailable = harness.client.put(path, json={**payload, "retention_days": 9}, headers={"Authorization": "su"})
    assert unavailable.status_code == 503 and "private details" not in unavailable.text
    assert data(get(harness, path))["retention_days"] == 7
    harness.catalog.actors.pop("su")
    assert harness.client.put(path, json=payload, headers={"Authorization": "su"}).status_code == 403


def test_trj_query_cleaned_files_keep_persisted_summary_metrics(harness, monkeypatch):
    from unittest.mock import Mock

    from ops.db.trajectory.queries import ExecutionCatalog
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.projection import execution_values

    run = harness.add_run(age_days=8)
    row = harness.catalog.resolve(["t1"], "123")
    meta = harness.service.archive.manifest(row)
    manifest_run = next(
        value for value in meta["runs"] if value["trajectory_id"] == run.id
    )
    nodes, root, _ = harness.service.load(
        Actor("admin", "t1", "OPS"), row, run.id, harness.service.budget()
    )
    saved = execution_values("123", manifest_run, nodes, root)
    original = dict(saved)

    # Control the PG persistence boundary; the router and file cleanup remain real.
    def expired(identity, ids):
        assert identity.tenant_id == "t1" and ids == [run.id]
        saved["status"] = "expired"

    harness.store.expire_callback = expired
    cleaned = data(
        harness.client.post(
            "/trajectory/cleanup",
            json={"before_days": 7},
            headers={"Authorization": "admin"},
        )
    )
    assert cleaned["deleted_runs"] == 1 and cleaned["failed_runs"] == 0
    assert not (harness.root / "t1/u1/7/123" / f"{run.id}.otlp.jsonl").exists()
    assert {key: value for key, value in saved.items() if key != "status"} == {
        key: value for key, value in original.items() if key != "status"
    }

    catalog = Mock()
    catalog.list_records.return_value = ([
        ExecutionCatalog._dto(
            {
                **row,
                **saved,
                "runs": [
                    {
                        "id": run.id,
                        "status": "expired",
                        "turn": saved["turn_no"],
                        "matches": True,
                    }
                ],
                "execution_count": saved["turn_no"],
                "matching_execution_count": 1,
                "cumulative_duration_ms": saved["duration_ms"],
                **{
                    "cumulative_" + key: saved[key]
                    for key in ("input_tokens", "output_tokens", "total_tokens")
                },
            },
            "conversation",
        )
    ], 1)
    catalog.statistics.return_value = {
        "complete": True,
        "duration": {"mean_ms": saved["duration_ms"]},
    }
    harness.service.execution_catalog = catalog

    def forbidden(*args, **kwargs):
        raise AssertionError("Summary query attempted to read cleaned files")

    monkeypatch.setattr(harness.service.archive, "manifest", forbidden)
    monkeypatch.setattr(harness.service, "load", forbidden)
    response = data(
        get(harness, "/trajectory/records", view="conversation", status="expired")
    )
    item = response["items"][0]
    assert (
        item["availability"] == "expired"
        and item["duration_ms"] == original["duration_ms"]
    )
    assert item["usage"] == {
        "input": original["input_tokens"],
        "output": original["output_tokens"],
        "total": original["total_tokens"],
        "complete": True,
    }
    assert response["summary"] == catalog.statistics.return_value


def test_trj_query_su_manual_cleanup_deletes_only_the_selected_tenant(harness):
    harness.add_run(age_days=8)
    harness.add_conversation("124", "t2", "u2")
    harness.add_run("124", age_days=8)
    before = data(get(harness, "/trajectory/conversations/123", actor="su"))
    target = data(get(harness, "/trajectory/conversations/124", actor="su", tenant_id="t2"))
    assert any(row["availability"] == "available" for row in target["executions"])
    path = "/trajectory/cleanup"
    assert harness.client.post(path, json={"before_days": 7}, headers={"Authorization": "su"}).status_code == 422
    assert harness.client.post(path, json={"before_days": 7, "tenant_id": "t2"}, headers={"Authorization": "admin"}).status_code == 404
    result = data(harness.client.post(path, json={"before_days": 7, "tenant_id": "t2"}, headers={"Authorization": "su"}))
    assert result["deleted_runs"] == 1 and result["done"]
    after = data(get(harness, "/trajectory/conversations/123", actor="su"))
    assert [(row["trajectory_id"], row["availability"]) for row in after["executions"]] == [
        (row["trajectory_id"], row["availability"]) for row in before["executions"]
    ]
    cleaned = data(get(harness, "/trajectory/conversations/124", actor="su", tenant_id="t2"))
    assert all(row["availability"] != "available" for row in cleaned["executions"])
