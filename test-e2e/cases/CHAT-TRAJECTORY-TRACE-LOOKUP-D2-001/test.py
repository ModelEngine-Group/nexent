# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify trajectory lookup and message references against committed PostgreSQL rows."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import insert
from sqlalchemy.schema import CreateSchema

from contracts.constants import environment
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.agent_admission import ConversationRunAdmission
from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.trajectory.capture import CaptureCatalog
from nexent.monitor.trajectory.store import CaptureIdentity, TrajectoryFileStore
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.conversation_record import ConversationMessageUnit
from management.db.conversation.models import ConversationShare
from infrastructure.rdb.conversation_source import ConversationSourceImage, ConversationSourceSearch
from nexent.core.concurrency import LanePolicy, ThreadManager
from ops.api.trajectory import routes as api
from ops.db.trajectory.catalog import TrajectoryCatalog
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.inspection import TrajectoryService
from shared.factories.scratch_database import isolated_product_database

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-TRACE-LOOKUP-D2-001"), pytest.mark.stage("D2")]

USERS = {
    "owner": ("tenant-a", ("USER",)),
    "ops": ("tenant-a", ("OPS",)),
    "dev": ("tenant-a", ("DEV",)),
    "other": ("tenant-b", ("OPS",)),
    "su": ("tenant-b", ("SU",)),
}


def add_conversation(owner="owner", agent=101):
    with get_db_session() as session:
        record = ConversationRecord(created_by=owner, agent_id=agent, conversation_title=f"Fixture {owner}")
        session.add(record)
        session.flush()
        return str(record.conversation_id)


def add_message(conversation, content):
    with get_db_session() as session:
        message = ConversationMessage(conversation_id=int(conversation), message_role="user", message_content=content)
        session.add(message)
        session.flush()
        return str(message.message_id)


def update_row(model, row_id, **values):
    with get_db_session() as session:
        row = session.get(model, int(row_id))
        for name, value in values.items():
            setattr(row, name, value)


@pytest.fixture
def lookup(tmp_path, monkeypatch):
    with isolated_product_database(), TemporaryDirectory(dir=tmp_path) as directory:
        workspace = Path(directory)
        root = workspace / "trajectory"
        models = (AgentInfo, UserAccount, UserTenant, ConversationRecord, ConversationRunAdmission, ConversationMessage,
                  ConversationMessageUnit, ConversationShare, ConversationSourceImage, ConversationSourceSearch)
        tables = [model.__table__ for model in models]
        with db_client.engine.begin() as connection:
            connection.execute(CreateSchema(SCHEMA, if_not_exists=True))
            TableBase.metadata.create_all(connection, tables=tables)
        with get_db_session() as session:
            for user, (tenant, roles) in USERS.items():
                session.add(UserAccount(user_id=user, user_roles=list(roles)))
                session.add(UserTenant(user_id=user, tenant_id=tenant))

        now = [datetime.now(UTC)]
        capture = CaptureCatalog()

        def sources(identity, upper):
            return capture.source_messages(
                identity.tenant_id, identity.owner_user_id, identity.conversation_id, upper=upper
            )

        catalog = TrajectoryCatalog()
        store = TrajectoryFileStore(root, authorize=capture.authorize, source_query=sources, clock=lambda: now[0])
        service = TrajectoryService(store, catalog, ReferenceStore(), source_query=sources)
        manager = ThreadManager("trajectory-lookup-pg", {"trajectory-read": LanePolicy("trajectory-read", 2, 2)})
        app = FastAPI()
        app.include_router(api.router)
        app.state.thread_manager = manager

        def identity(header):
            tenant, roles = USERS.get(header, (None, ()))
            return header if tenant else None, tenant, roles

        monkeypatch.setattr(api, "get_current_user_context", identity)
        monkeypatch.setattr(api, "get_service", lambda: service)
        manager.start()
        try:
            with TestClient(app) as client:
                yield SimpleNamespace(client=client, manager=manager, store=store, root=root,
                                      upload_dir=workspace / "uploads", now=now)
        finally:
            asyncio.run(manager.shutdown(timeout=5))
            assert manager.state.value == "closed"
            assert manager.snapshot().active_count == 0
    assert not workspace.exists()


def archive_run(lookup, conversation, message, *, agent="101", gap=False, output="fixture answer",
                extra_outputs=(), version_name=None):
    identity = CaptureIdentity("tenant-a", "owner", conversation, agent)
    run, root, child, nested, sibling = (str(uuid4()) for _ in range(5))
    trace_id = uuid4().hex
    start = lookup.now[0] - timedelta(seconds=2)
    start_ns = int(start.timestamp() * 1e9)
    spans = []
    entries = [(root, None, "AGENT", output), (child, 1, "AGENT", "child result"),
               (nested, 2, "LLM", "child result"), (sibling, 1, "LLM", "child result")]
    entries.extend((str(uuid4()), 1, "LLM", extra) for extra in extra_outputs)
    for index, (node, parent, kind, body) in enumerate(entries, start=1):
        values = {
            "tenant.id": identity.tenant_id,
            "nexent.owner_user_id": identity.owner_user_id,
            "conversation.id": conversation,
            "session.id": conversation,
            "nexent.trace_id": conversation,
            "nexent.trajectory_id": run,
            "nexent.record_id": node,
            "nexent.invocation_id": child if node in {child, nested} else root,
            "openinference.span.kind": kind,
            "output.value": body,
        }
        if node in {child, nested}:
            values["nexent.parent_invocation_id"] = root
        if kind == "LLM":
            values["nexent.attempt_id"] = node
        span = {
            "traceId": trace_id,
            "spanId": f"{index:016x}",
            "name": "Fixture Agent" if kind == "AGENT" else "Fixture model",
            "startTimeUnixNano": str(start_ns + index * 1000),
            "endTimeUnixNano": str(start_ns + 1_000_000_000),
            "kind": 1,
            "status": {"code": 1},
        }
        if parent is not None:
            span["parentSpanId"] = f"{parent:016x}"
            values["nexent.parent_record_id"] = (root, child)[parent - 1]
        span["attributes"] = [{"key": key, "value": {"stringValue": value}} for key, value in values.items()]
        if node == root and version_name is not None:
            span["attributes"].extend([
                {"key": "nexent.trajectory.root", "value": {"boolValue": True}},
                {"key": "agent.version_no", "value": {"intValue": "1"}},
                {"key": "agent.version_name", "value": {"stringValue": version_name}},
            ])
        spans.append(span)
    request = {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}
    with lookup.store.start(identity, run, str(uuid4()), core_type="smolagents", started_at=start,
                            source_message_id=message) as writer:
        writer.append([request], batch_id=str(uuid4()), expected_offset=0)
        if gap:
            writer.mark_incomplete("queue_full")
        writer.finish("completed", finished_at=lookup.now[0])
    parents = {node: entries[parent - 1][0] if parent is not None else None for node, parent, _, _ in entries}
    return SimpleNamespace(id=run, identity=identity, parents=parents, root=root, child=child, nested=nested)


def get(lookup, conversation, suffix="", *, actor="ops", **params):
    response = lookup.client.get(f"/trajectory/conversations/{conversation}{suffix}",
                                 headers={"Authorization": actor}, params=params)
    assert response.headers["cache-control"] == "private,no-store"
    return response


def data(response):
    assert response.status_code == 200, response.text
    assert response.json()["code"] == 0
    return response.json()["data"]


def test_trace_lookup_keeps_pg_identity_and_first_archive_directory(lookup):
    with get_db_session() as session:
        session.add(AgentInfo(agent_id=101, tenant_id="tenant-a", name="Deleted fixture Agent", delete_flag="Y"))
    conversation = add_conversation()
    first = archive_run(lookup, conversation, add_message(conversation, "first"))
    update_row(ConversationRecord, conversation, agent_id=202)
    following = [archive_run(lookup, conversation, add_message(conversation, f"turn {turn}"), agent="202")
                 for turn in (2, 3)]
    page = data(get(lookup, conversation, limit=1, actor="su", tenant_id="tenant-a"))
    executions = list(page["executions"])
    while page["next_cursor"]:
        page = data(get(lookup, conversation, limit=1, cursor=page["next_cursor"], actor="su", tenant_id="tenant-a"))
        executions.extend(page["executions"])
    assert page["trace_id"] == page["conversation_id"] == conversation
    assert [(row["round_no"], row["trajectory_id"]) for row in executions] == [
        (index, recorded.id) for index, recorded in enumerate([first, *following], start=1)
    ]
    assert [row["root_agent_id"] for row in executions] == ["101", "202", "202"]
    assert (lookup.root / "tenant-a" / "owner" / "101" / conversation / "meta.json").is_file()
    assert not (lookup.root / "tenant-a" / "owner" / "202" / conversation).exists()
    nodes = data(get(lookup, conversation, "/snapshot", trajectory_id=first.id))["nodes"]
    assert {node["id"]: node["parent_id"] for node in nodes} == first.parents
    assert sum(node["kind"] == "model" for node in nodes) == 2
    by_id = {node["id"]: node for node in nodes}
    assert by_id[first.nested]["attributes"] == {
        "nexent.invocation_id": first.child,
        "nexent.parent_invocation_id": first.root,
        "nexent.attempt_id": first.nested,
    }
    assert {node["attributes"]["nexent.attempt_id"] for node in nodes if node["kind"] == "model"} == {
        node["id"] for node in nodes if node["kind"] == "model"
    }

    unknown = add_conversation(agent=None)
    no_agent = archive_run(lookup, unknown, add_message(unknown, "without a root agent"), agent=None)
    assert data(get(lookup, unknown))["executions"][0]["trajectory_id"] == no_agent.id
    assert (lookup.root / "tenant-a" / "owner" / "_unknown" / unknown / "meta.json").is_file()


def test_trace_lookup_missing_archive_is_distinct_from_exhausted_lookup(lookup):
    conversation = add_conversation()
    missing = data(get(lookup, conversation))
    assert missing["trace_id"] == conversation
    assert missing["availability"] == "not_captured" and not missing["executions"]
    assert not (lookup.root / "tenant-a" / "owner").exists()
    other_owner = lookup.root / "tenant-a" / "unrelated-owner"
    other_owner.mkdir(parents=True)
    owner = lookup.root / "tenant-a" / "owner"
    owner.mkdir()
    for candidate in range(1, 4098):
        (owner / str(candidate)).mkdir()
    exhausted = get(lookup, conversation)
    assert exhausted.status_code == 503 and exhausted.headers["retry-after"] == "2"
    assert exhausted.json() == {"detail": {"code": "lookup_unavailable"}}
    assert list(other_owner.iterdir()) == []
    assert len(list(owner.iterdir())) == 4097


def test_trace_lookup_pg_message_cursor_and_content_version(lookup):
    conversation = add_conversation()
    body = "第一条😀\n" * 1500
    original = [add_message(conversation, text) for text in (body, "second", "third")]
    assert "messages" not in data(get(lookup, conversation))
    page = data(get(lookup, conversation, include="messages", limit=1))
    reference = "/contents/" + page["messages"][0]["content_id"]
    assert not page["messages"][0]["complete"]
    assert page["coverage"]["chat"]["has_more"] and page["coverage"]["chat"]["complete"]
    add_message(conversation, "arrived after the snapshot")
    update_row(ConversationMessage, original[1], message_content="second edited before reading")
    seen = [page["messages"][0]]
    while page["message_cursor"]:
        page = data(get(lookup, conversation, include="messages", limit=1, message_cursor=page["message_cursor"]))
        assert page["coverage"]["chat"]["message_id_upper"] == original[-1]
        seen.extend(page["messages"])
    assert [message["message_id"] for message in seen] == original
    assert seen[1]["preview"] == "second edited before reading"
    assert page["coverage"]["chat"]["has_more"] is False
    offset, chunks = 0, []
    while offset < len(body.encode()):
        part = data(get(lookup, conversation, reference, offset=offset, limit=2048))
        assert 0 < len(part["text"].encode()) <= 2048
        chunks.append(part["text"])
        assert part["next_offset"] == offset + len(part["text"].encode())
        offset = part["next_offset"]
    assert "".join(chunks) == body
    for values in ({"message_content": "changed"}, {"delete_flag": "Y"}):
        update_row(ConversationMessage, original[0], **values)
        response = get(lookup, conversation, reference)
        assert response.status_code == 409 and response.json()["detail"]["code"] == "snapshot_reset"
    assert get(lookup, conversation, limit=201).status_code == 422
    assert get(lookup, conversation, reference, limit=1048577).status_code == 422


def test_trace_lookup_long_messages_enforce_page_and_body_budgets(lookup):
    conversation = add_conversation()
    body = "首😀\n" * 150_000
    large = add_message(conversation, body)
    with get_db_session() as session:
        session.execute(insert(ConversationMessage), [
            {"conversation_id": int(conversation), "message_role": "user", "message_content": "汉😀" * 900}
            for _ in range(405)
        ])
        expected = [str(message_id) for message_id, in session.query(ConversationMessage.message_id)
                    .filter_by(conversation_id=int(conversation)).order_by(ConversationMessage.message_id)]

    default = get(lookup, conversation, include="messages")
    default_page = data(default)
    assert len(default_page["messages"]) == 50
    assert len(default.content) <= 2 * 1024 * 1024
    content_id = default_page["messages"][0]["content_id"]
    assert default_page["messages"][0]["message_id"] == large
    assert default_page["messages"][0]["byte_count"] == len(body.encode())

    cursor, seen = None, []
    for expected_count in (200, 200, 6):
        params = {"message_cursor": cursor} if cursor else {}
        response = get(lookup, conversation, include="messages", limit=200, **params)
        page = data(response)
        assert len(response.content) <= 2 * 1024 * 1024
        assert len(page["messages"]) == expected_count
        assert all(len(message["preview"].encode()) <= 4096 for message in page["messages"])
        assert page["coverage"]["chat"]["message_id_upper"] == expected[-1]
        seen.extend(message["message_id"] for message in page["messages"])
        cursor = page["message_cursor"]
    assert cursor is None and seen == expected

    offset, chunks = 0, []
    for _ in range(2):
        part = data(get(lookup, conversation, "/contents/" + content_id, offset=offset))
        text = part["text"]
        chunks.append(text)
        assert 0 < len(text.encode()) <= 1024 * 1024
        offset += len(text.encode())
        assert part["next_offset"] == offset
    assert "".join(chunks) == body

    with get_db_session() as session:
        session.query(ConversationMessage).filter_by(conversation_id=int(conversation)).filter(
            ConversationMessage.message_id != int(large)
        ).update({ConversationMessage.message_content: "\x01" * 4096})
    # JSON escaping expands each control character to six bytes. Follow the
    # returned prefix, not the requested page size, across the committed rows.
    cursor, seen = None, []
    while len(seen) < len(expected):
        params = {"message_cursor": cursor} if cursor else {}
        response = get(lookup, conversation, include="messages", limit=200, **params)
        page = data(response)
        assert len(response.content) <= 2 * 1024 * 1024
        messages = page["messages"]
        assert 0 < len(messages) < 200
        assert all(message["preview"] == "\x01" * 4096 for message in messages if message["message_id"] != large)
        seen.extend(message["message_id"] for message in messages)
        assert seen == expected[:len(seen)]
        cursor = page["message_cursor"]
        assert page["coverage"]["chat"]["message_id_upper"] == expected[-1]
        assert page["coverage"]["chat"]["has_more"] is (len(seen) < len(expected))
        assert bool(cursor) == (len(seen) < len(expected))
    assert cursor is None and seen == expected
    smaller = get(lookup, conversation, include="messages", limit=50)
    assert len(smaller.content) <= 2 * 1024 * 1024
    assert [message["message_id"] for message in data(smaller)["messages"]] == expected[:50]


def test_trace_lookup_indivisible_execution_exceeds_page_budget(lookup):
    conversation = add_conversation()
    message = add_message(conversation, "oversized execution summary")
    # Unlike a list of previews, a single archived version label cannot be split.
    archive_run(lookup, conversation, message, version_name="中" * 700_000)
    response = get(lookup, conversation, limit=1)
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert response.json() == {"detail": {"code": "conversation_page_budget_exceeded"}}


def test_trace_lookup_run_pages_keep_publication_and_invalidate_after_cleanup(lookup):
    conversation = add_conversation()
    old = archive_run(lookup, conversation, add_message(conversation, "about to expire"))
    lookup.now[0] += timedelta(days=29)
    published = [old, *[archive_run(lookup, conversation, add_message(conversation, f"turn {index}"))
                        for index in range(1, 203)]]
    default = get(lookup, conversation)
    first = data(default)
    assert len(first["executions"]) == 50
    assert len(default.content) <= 2 * 1024 * 1024
    page_response = get(lookup, conversation, limit=200)
    page = data(page_response)
    assert len(page["executions"]) == 200
    assert len(page_response.content) <= 2 * 1024 * 1024
    newest = archive_run(lookup, conversation, add_message(conversation, "outside the snapshot"))
    next_page = data(get(lookup, conversation, limit=200, cursor=page["next_cursor"]))
    assert next_page["next_cursor"] is None
    assert [run["trajectory_id"] for run in page["executions"] + next_page["executions"]] == [
        run.id for run in published
    ]
    fresh_page = data(get(lookup, conversation, limit=200))
    fresh_tail = data(get(lookup, conversation, limit=200, cursor=fresh_page["next_cursor"]))
    assert fresh_tail["executions"][-1]["trajectory_id"] == newest.id

    archived = data(get(lookup, conversation, "/snapshot", trajectory_id=old.id))
    root = next(node for node in archived["nodes"] if node["id"] == old.root)
    content = "/contents/" + root["output"]["content_id"]
    lookup.now[0] += timedelta(days=2)
    assert data(get(lookup, conversation, content))["text"] == "fixture answer"
    assert lookup.store.cleanup(old.identity, before_days=30)["deleted_runs"] == 1
    stale = get(lookup, conversation, cursor=page["next_cursor"])
    assert stale.status_code == 409 and stale.json() == {"detail": {"code": "snapshot_reset"}}
    assert get(lookup, conversation, content).status_code == 410
    refreshed = data(get(lookup, conversation, include="messages"))
    assert refreshed["messages"][0]["preview"] == "about to expire"
    assert refreshed["coverage"]["chat"]["complete"]


@pytest.mark.parametrize("wide", [False, True], ids=["node-count", "node-bytes"])
def test_trace_lookup_snapshot_segments_respect_count_and_byte_budgets(lookup, wide):
    conversation = add_conversation()
    message = add_message(conversation, "archive budget input")
    outputs = ["汉" * 5461] * 270 if wide else ["child output"] * 505
    body = "档😀\n" * 150_000 if wide else "fixture answer"
    recorded = archive_run(lookup, conversation, message, output=body, extra_outputs=outputs)
    suffix = "/snapshot"
    params = {"trajectory_id": recorded.id}
    assert get(lookup, conversation, suffix, limit=501, **params).status_code == 422

    cursor, seen = None, []
    for _ in range(4):
        response = get(lookup, conversation, suffix, limit=500,
                       **params, **({"cursor": cursor} if cursor else {}))
        page = data(response)
        assert len(response.content) <= 8 * 1024 * 1024
        assert len(page["nodes"]) + len(page["context_nodes"]) <= 500
        if not cursor:
            assert page["next_cursor"]
            if wide:
                assert len(response.content) > 7 * 1024 * 1024
                root = next(node for node in page["nodes"] if node["id"] == recorded.root)
                body_ref = "/contents/" + root["output"]["content_id"]
                first = data(get(lookup, conversation, body_ref))
                tail = data(get(lookup, conversation, body_ref, offset=first["next_offset"]))
                assert not first["complete"] and tail["complete"]
                assert 0 < len(first["text"].encode()) <= 1024 * 1024
                assert 0 < len(tail["text"].encode()) <= 1024 * 1024
                assert first["text"] + tail["text"] == body
        else:
            root, = [node for node in page["context_nodes"] if node["parent_id"] is None]
            assert root["id"] == page["root_node_id"]
        seen.extend(node["id"] for node in page["nodes"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert cursor is None
    assert len(seen) == len(recorded.parents) and set(seen) == set(recorded.parents)


def test_trace_lookup_signed_share_cannot_read_private_trajectory(lookup, monkeypatch):
    # The file service creates its upload directory when the routes are imported.
    monkeypatch.setattr(environment, "UPLOAD_FOLDER", str(lookup.upload_dir))
    from management.api.conversation import management as conversation_management
    from management.api.conversation import share as conversation_share
    from permission.authentication.session import get_current_user_context

    monkeypatch.setattr(environment, "GATEWAY_AUTH_ENABLED", True)
    monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", token_hex(32))
    monkeypatch.setattr(api, "get_current_user_context", get_current_user_context)
    management = FastAPI()
    management.include_router(conversation_management.router)
    management.include_router(conversation_share.router)
    management.add_middleware(GatewayIdentityMiddleware, audience="management")
    ops = FastAPI()
    ops.include_router(api.router)
    ops.state.thread_manager = lookup.manager
    ops.add_middleware(GatewayIdentityMiddleware, audience="ops")

    conversation = add_conversation()
    message = add_message(conversation, "private conversation message")
    recorded = archive_run(lookup, conversation, message)
    token = uuid4().hex
    frozen = {"message": [{"role": "user", "message": "public snapshot"}]}
    with get_db_session() as session:
        session.add(ConversationShare(share_token=token, conversation_id=int(conversation), tenant_id="tenant-a",
                                      snapshot_json=frozen, status="active"))
    archive = next(lookup.root.rglob(f"{recorded.id}.otlp.jsonl"))
    original_archive = archive.read_bytes()

    owner = {"user_id": "owner", "tenant_id": "tenant-a", "kind": "session", "user_roles": ["USER"]}
    admin = {"user_id": "ops", "tenant_id": "tenant-a", "kind": "session", "user_roles": ["OPS"]}
    legacy_path = f"/conversation/{conversation}"
    share_path = f"/share/{token}"
    trajectory_path = f"/trajectory/conversations/{conversation}"
    share_headers = {IDENTITY_HEADER: sign_identity(None, "management", "GET", share_path, b"")}

    def signed_get(client, audience, path, identity, **params):
        request = client.build_request("GET", path, params=params)
        request.headers[IDENTITY_HEADER] = sign_identity(identity, audience, "GET", path, request.url.query)
        return client.send(request)

    with TestClient(management) as legacy, TestClient(ops) as trajectories:
        before = data(signed_get(legacy, "management", legacy_path, owner))
        history, = before
        assert history["conversation_id"] == conversation
        row, = history["message"]
        assert row["message_id"] == int(message) and row["message"] == "private conversation message"
        public = data(legacy.get(share_path, headers=share_headers))
        assert public["conversation_id"] == int(conversation) and public["snapshot"] == frozen

        detail = data(signed_get(trajectories, "ops", trajectory_path, admin, include="messages"))
        assert detail["trace_id"] == detail["conversation_id"] == history["conversation_id"]
        reference = detail["messages"][0]["content_id"]
        for suffix, params in (("", {}), ("/snapshot", {"trajectory_id": recorded.id}),
                               (f"/contents/{reference}", {})):
            path = trajectory_path + suffix
            for headers in (share_headers, {"Authorization": f"Bearer {token}"}):
                denied = trajectories.get(path, headers=headers, params=params)
                assert denied.status_code == 401
                assert denied.json() == {"message": "Gateway identity required or invalid"}
            denied = signed_get(trajectories, "ops", path, owner, **params)
            assert denied.status_code == 403 and denied.json() == {"detail": {"code": "administrator_required"}}
        assert data(signed_get(legacy, "management", legacy_path, owner)) == before

        unarchived = add_conversation()
        add_message(unarchived, "legacy history without a capture")
        legacy_history, = data(signed_get(legacy, "management", f"/conversation/{unarchived}", owner))
        unarchived_detail = data(signed_get(trajectories, "ops", f"/trajectory/conversations/{unarchived}", admin))
        assert unarchived_detail["availability"] == "not_captured"
        assert unarchived_detail["trace_id"] == legacy_history["conversation_id"] == unarchived
    assert archive.read_bytes() == original_archive


def test_trace_lookup_retention_reports_separate_archive_and_chat_coverage(lookup):
    conversation = add_conversation()
    first = archive_run(lookup, conversation, add_message(conversation, "first"))
    full = data(get(lookup, conversation, include="messages"))["coverage"]
    assert full["chat"]["complete"] and full["conversation"]["complete"]
    initial = data(get(lookup, conversation, "/snapshot", trajectory_id=first.id))
    root = next(node for node in initial["nodes"] if node["parent_id"] is None)
    archive_body = "/contents/" + root["output"]["content_id"]
    assert data(get(lookup, conversation, archive_body))["text"] == "fixture answer"
    lookup.now[0] += timedelta(days=31)
    assert data(get(lookup, conversation, archive_body))["text"] == "fixture answer"
    assert lookup.store.cleanup(first.identity, before_days=30, scheduled=True)["deleted_runs"] == 1
    message = add_message(conversation, "fresh")
    archive_run(lookup, conversation, message)
    view = data(get(lookup, conversation, include="messages", limit=1))
    assert view["availability"] == "available"
    assert view["coverage"]["chat"]["complete"] and view["coverage"]["chat"]["has_more"]
    assert view["coverage"]["retention_window"]["complete"]
    assert view["coverage"]["retention_window"]["execution_count"] == 1
    assert "expired" in view["coverage"]["conversation"]["reasons"]
    assert get(lookup, conversation, archive_body).status_code == 410
    lookup.now[0] += timedelta(days=31)
    assert lookup.store.cleanup(first.identity, before_days=30, scheduled=True)["deleted_runs"] == 1
    expired = data(get(lookup, conversation, include="messages"))
    assert expired["trace_id"] == conversation and expired["availability"] == "expired"
    assert [row["preview"] for row in expired["messages"]] == ["first", "fresh"]


@pytest.mark.parametrize(("late_start", "reason"), [(True, "has_uncaptured_history"), (False, "had_capture_gap")])
def test_trace_lookup_pg_history_keeps_incomplete_capture_visible(lookup, late_start, reason):
    conversation = add_conversation()
    if late_start:
        add_message(conversation, "before capture was enabled")
    recorded = archive_run(lookup, conversation, add_message(conversation, "capture input"), gap=not late_start)
    view = data(get(lookup, conversation, include="messages"))
    assert view["executions"][0]["trajectory_id"] == recorded.id
    assert view["coverage"]["chat"]["complete"] and not view["coverage"]["chat"]["has_more"]
    assert not view["coverage"]["conversation"]["complete"]
    assert reason in view["coverage"]["conversation"]["reasons"]


def test_trace_lookup_rechecks_committed_owner_and_preserves_other_conversations(lookup):
    own = add_conversation()
    canary = add_conversation(owner="other")
    canary_message = add_message(canary, "other tenant canary")
    own_message = add_message(own, "owned history")
    view = data(get(lookup, own, include="messages"))
    reference = "/contents/" + view["messages"][0]["content_id"]
    missing = get(lookup, "2147483647")
    for suffix in ("", "/snapshot"):
        params = {"trajectory_id": str(uuid4())} if suffix == "/snapshot" else {}
        denied = get(lookup, own, suffix, actor="other", **params)
        assert denied.status_code == missing.status_code == 404 and denied.json() == missing.json()
        for actor in ("owner", "dev"):
            assert get(lookup, own, suffix, actor=actor, **params).status_code == 403
    wrong_actor = get(lookup, own, reference, actor="other")
    assert wrong_actor.status_code == 422
    assert wrong_actor.json() == get(lookup, own, reference + "x").json()
    invalid_source = get(lookup, own, "/contents/" + view["snapshot_id"])
    assert invalid_source.status_code == 422 and invalid_source.json() == wrong_actor.json()
    for actor in ("owner", "dev"):
        assert get(lookup, own, reference, actor=actor).status_code == 403
    assert get(lookup, canary, reference).status_code == 404
    for invalid in ("0", "01", "-1", "2147483648"):
        assert get(lookup, invalid).status_code == 422
    assert get(lookup, own, cursor="invalid").status_code == 422
    assert data(get(lookup, own, reference))["text"] == "owned history"
    update_row(ConversationRecord, own, delete_flag="Y")
    assert get(lookup, own, reference).status_code == 404
    with get_db_session() as session:
        assert session.get(ConversationMessage, int(own_message)).message_content == "owned history"
        assert session.get(ConversationMessage, int(canary_message)).message_content == "other tenant canary"
