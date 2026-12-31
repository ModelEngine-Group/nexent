# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Progressive trajectory reads retain complete aggregates and immutable bindings."""

import json
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from nexent.monitor.trajectory.reader import TrajectoryReadBudgetExceeded
from ops.services.trajectory import progressive
from ops.services.trajectory.access import Actor
from ops.services.trajectory.inspection import TrajectoryService
from ops.services.trajectory.primitives import CURRENT_CANCEL, Budget, QueryError
from test.backend.services.trajectory.test_snapshot_pages import ACTOR, BODY, capture


@pytest.fixture
def archive(tmp_path):
    service, run = capture(
        tmp_path,
        [
            ("root", "AGENT", {"nexent.trajectory.root": "true"}),
            ("model", "LLM", {"output.value": BODY, "llm.token_count.total": "21"}),
            ("tool", "TOOL", {"input.value": "test"}),
        ],
        root_end_ns=1_120_000_000,
    )
    path = service.archive.store.root / "t/u/7/1" / f"{run}.otlp.jsonl"
    return service, run, path


def _read(service, run, **params):
    return service.snapshot(ACTOR, "1", run, progressive=True, **params)


def _finish(service, run, page, **params):
    for _ in range(100):
        if not page.get("preparing"):
            return page
        previous = page["processed_bytes"]
        page = _read(service, run, resume_cursor=page["resume_cursor"], **params)
        if page.get("preparing"):
            assert previous < page["processed_bytes"] < page["total_bytes"]
    pytest.fail("Preparation did not finish")


def test_legacy_reads_charge_one_archive_and_unchanged_pages_are_free(archive, mocker):
    service, run, path = archive
    service.max_bytes = size = path.stat().st_size
    budgets = []
    original = service.budget

    def budget():
        budgets.append(original())
        return budgets[-1]

    mocker.patch.object(service, "budget", side_effect=budget)
    first = service.snapshot(ACTOR, "1", run, limit=1)
    second = service.snapshot(ACTOR, "1", run, cursor=first["next_cursor"])
    assert second["nodes"] and [b.used_bytes for b in budgets] == [size, 0]
    assert _read(service, run, limit=1)["nodes"] == first["nodes"]
    assert budgets[-1].used_bytes == 0


def test_single_large_body_resumes_without_rehashing_or_losing_context(archive, mocker):
    service, run, path = archive
    service.max_bytes = 4096
    with pytest.raises(QueryError, match="query_budget_exceeded"):
        service.snapshot(ACTOR, "1", run)
    sizes = []
    original = progressive._Reader._read

    def read(reader, size, offset):
        sizes.append(size)
        return original(reader, size, offset)

    mocker.patch.object(progressive._Reader, "_read", new=read)
    hash_again = mocker.patch("ops.services.trajectory.archive.prefix_hash")
    page = _read(service, run, limit=1)
    assert set(page) == {"preparing", "resume_cursor", "processed_bytes", "total_bytes"}
    assert page["processed_bytes"] == 4096 and page["total_bytes"] == path.stat().st_size
    assert service.summaries.size == 0
    first = _finish(service, run, page, limit=1)
    assert first["coverage"]["complete"] and not first["scope"]["complete"]
    root, = first["nodes"]
    assert (root["model_call_count"], root["tool_call_count"], root["usage"]["known"]["total"]) == (1, 1, 21)
    assert not service.preparations.pending
    page = _read(service, run, cursor=first["next_cursor"])
    assert [node["id"] for node in page["context_nodes"]] == ["root"]
    assert [node["name"] for node in page["nodes"]] == [
        "agent.before_first_call", "model", "tool", "agent.after_last_call",
    ]
    body = page["nodes"][1]["output"]
    assert BODY.startswith(body["text"]) and not body["complete"]
    service.archive._checksums.entries.clear()
    assert service.content(ACTOR, "1", body["content_id"])["text"] == BODY
    assert sum(sizes) == path.stat().st_size
    hash_again.assert_not_called()


def test_resume_keeps_page_identity_and_rechecks_actor_and_cleanup(archive, monkeypatch):
    service, run, _ = archive
    monkeypatch.setattr(progressive, "STEP_BYTES", 2048)
    pending = _read(service, run)
    token = pending["resume_cursor"]
    for params in ({"limit": 2}, {"node_id": "tool"}, {"progressive": False}):
        with pytest.raises(QueryError, match="invalid_reference"):
            service.snapshot(ACTOR, "1", run, resume_cursor=token, **{"progressive": True, **params})
    for actor, target in ((Actor("other", "t", "OPS"), run), (ACTOR, str(uuid4()))):
        with pytest.raises(QueryError, match="invalid_reference"):
            service.snapshot(actor, "1", target, progressive=True, resume_cursor=token)
    service.catalog.actor_active.return_value = False
    with pytest.raises(QueryError, match="administrator_required"):
        _read(service, run, resume_cursor=token)
    service.catalog.actor_active.return_value = True
    original = service.archive.manifest
    service.archive.manifest = Mock(side_effect=lambda row: {**original(row), "cleanup_version": 100})
    with pytest.raises(QueryError, match="snapshot_reset"):
        _read(service, run, resume_cursor=token)


@pytest.mark.parametrize("when", ["before", "during", "after", "content"])
def test_unconfirmed_or_changed_archive_never_publishes(archive, monkeypatch, when):
    service, run, path = archive
    monkeypatch.setattr(progressive, "STEP_BYTES", 4096)

    def change():
        raw = path.read_bytes()
        altered = raw.replace(b'"test"', b'"edit"')
        assert altered != raw
        path.write_bytes(altered)

    if when == "before":
        change()
    page = _read(service, run)
    if when == "during":
        change()
    if when in ("after", "content"):
        page = _finish(service, run, page)
        change()
    with pytest.raises(QueryError, match="trajectory_corrupt"):
        if when == "content":
            service.content(ACTOR, "1", page["nodes"][2]["output"]["content_id"])
        elif when == "after":
            _finish(service, run, _read(service, run))
        else:
            _finish(service, run, page)
    if when in ("before", "during"):
        assert service.summaries.size == 0


def test_cold_replica_catches_up_without_publishing_partial_nodes(archive, monkeypatch):
    service, run, _ = archive
    monkeypatch.setattr(progressive, "STEP_BYTES", 1024)
    other = TrajectoryService(service.archive.store, service.catalog, service.references)
    page = _read(service, run)
    for _ in range(14):
        page = _read(service, run, resume_cursor=page["resume_cursor"])
    generation = None
    for step in range(1, 16):
        caught = _read(other, run, resume_cursor=page["resume_cursor"])
        assert caught["processed_bytes"] == page["processed_bytes"] and "nodes" not in caught
        assert caught["catchup_bytes"] == step * 1024
        generation = generation or caught["catchup_id"]
        assert caught["catchup_id"] == generation
        page = caught
    result = _finish(other, run, page)
    assert result["nodes"][0]["model_call_count"] == 1


@pytest.mark.parametrize("limit", ["nodes", "metadata", "cancel", "expired", "bytes"])
def test_limits_are_enforced_across_steps(archive, monkeypatch, limit):
    service, run, _ = archive
    monkeypatch.setattr(progressive, "STEP_BYTES", 4096)
    page = _read(service, run)
    cancel = Event()
    token = CURRENT_CANCEL.set(cancel)
    if limit == "nodes":
        service.budget = lambda: Budget(max_nodes=1)
    elif limit == "metadata":
        service.budget = lambda: Budget(max_retained=1)
    elif limit == "cancel":
        cancel.set()
    elif limit == "expired":
        service.seconds = -1
    else:
        service.max_bytes = 0
    try:
        with pytest.raises(QueryError, match="query_budget_exceeded"):
            _finish(service, run, page)
    finally:
        CURRENT_CANCEL.reset(token)
    assert service.summaries.size == 0


@pytest.mark.parametrize("failure,code", [
    (TrajectoryReadBudgetExceeded("test"), "query_budget_exceeded"),
    (ValueError("test"), "trajectory_corrupt"),
])
def test_progressive_parser_errors_are_safe(archive, mocker, failure, code):
    service, run, _ = archive
    mocker.patch.object(progressive, "build_node_steps", side_effect=failure)
    with pytest.raises(QueryError, match=code):
        _read(service, run)
    assert service.summaries.size == 0


def test_index_releases_non_business_attributes_and_preserves_compacted_bodies(tmp_path):
    def encode(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    original = {"messages": [{"content": BODY, "role": "user"}]}
    raw = encode({"request": original, "response": {"result": "ok"}})
    service, run = capture(tmp_path, [
        ("root", "AGENT", {"input.value": "input"}),
        ("model.attempt", "LLM", {
            "input.value": encode(original), "nexent.raw.value": raw,
            **{f"ignored.{n}": "x" * 15000 for n in range(10)},
        }),
    ])
    service.budget = lambda: Budget(max_retained=64 * 1024)
    with pytest.raises(QueryError, match="query_budget_exceeded"):
        service.snapshot(ACTOR, "1", run)
    page = _read(service, run)
    model = page["nodes"][1]
    for slot, expected in (("raw", raw), ("input", encode(original))):
        assert service.content(ACTOR, "1", model[slot]["content_id"])["text"] == expected


def test_large_content_reverifies_cold_mount_in_steps(archive, monkeypatch):
    service, run, path = archive
    page = _read(service, run)
    content_id = page["nodes"][2]["output"]["content_id"]
    replacement = path.with_suffix(".copy")
    replacement.write_bytes(path.read_bytes())
    replacement.replace(path)
    service.max_bytes = 3000
    monkeypatch.setattr(progressive, "STEP_BYTES", 2048)
    first = service.content(ACTOR, "1", content_id, progressive=True, limit=45)
    assert first["processed_bytes"] == 2048 and "text" not in first
    with pytest.raises(QueryError, match="invalid_reference"):
        service.content(
            ACTOR, "1", content_id, progressive=True, offset=1, limit=45,
            resume_cursor=first["resume_cursor"],
        )
    with pytest.raises(QueryError, match="invalid_reference"):
        _read(service, run, resume_cursor=first["resume_cursor"])
    chunk = first
    for _ in range(50):
        chunk = service.content(
            ACTOR, "1", content_id, progressive=True, limit=45,
            resume_cursor=chunk["resume_cursor"],
        )
        if not chunk.get("preparing"):
            break
    assert BODY.startswith(chunk["text"])
    next_chunk = service.content(ACTOR, "1", content_id, progressive=True, offset=chunk["next_offset"])
    assert chunk["text"] + next_chunk["text"] == BODY


def test_independent_jobs_and_exclusive_claim(archive, monkeypatch):
    service, run, _ = archive
    monkeypatch.setattr(progressive, "STEP_BYTES", 1024)
    pages = [_read(service, run) for _ in range(6)]
    assert len(service.preparations.pending) == 6
    for page in pages:
        token = page["resume_cursor"]
        progress = _read(service, run, resume_cursor=token)
        assert progress["processed_bytes"] == 2048
    job = service.references.resolve(pages[0]["resume_cursor"], "preparation")["job"]
    with service.preparations._claim(job) as entry:
        assert entry[3].fd is entry[3].budget is None
        with pytest.raises(QueryError, match="query_busy"):
            _read(service, run, resume_cursor=pages[0]["resume_cursor"])
    monkeypatch.setattr(progressive, "_CACHE_BYTES", 100)
    with pytest.raises(QueryError, match="query_busy"):
        _read(service, run)
    assert not service.preparations.active and len(service.preparations.pending) == 5


def test_progressive_parser_rejects_large_inflight_containers(tmp_path):
    raw = json.dumps({"values": [{"stringValue": "x"}] * 20_000}).encode()
    path = tmp_path / "values.json"
    path.write_bytes(raw)
    reader = progressive._Reader(len(raw), 4096)
    reader.budget = Budget()
    with path.open("rb") as source, pytest.raises(TrajectoryReadBudgetExceeded, match="workspace"):
        reader.fd = source.fileno()
        list(reader.requests())


def test_change_to_pinned_file_during_render_never_returns_data(archive, monkeypatch):
    service, run, path = archive
    original = service._dto

    def render(*args):
        dto = original(*args)
        path.write_bytes(path.read_bytes().replace(b'"test"', b'"edit"'))
        return dto

    monkeypatch.setattr(service, "_dto", render)
    with pytest.raises(QueryError, match="trajectory_corrupt"):
        _read(service, run, limit=1)


def test_one_otlp_batch_drops_previews_before_accumulating_them(tmp_path):
    from nexent.monitor.trajectory.reader import READ_CHECKPOINT, Text

    path = tmp_path / "many-bodies"
    raw = json.dumps([{"key": "output.value", "value": {"stringValue": "x" * 16384}}] * 320).encode()
    path.write_bytes(raw)
    reader = progressive._Reader(len(raw), 65536)
    reader.budget = Budget()
    with path.open("rb") as source:
        reader.fd = source.fileno()
        items, = [item for item in reader.request_steps() if item is not READ_CHECKPOINT]
    assert len(items) == 320 and reader.workspace() < 1024 * 1024
    for item in items:
        value = item["value"]["stringValue"]
        assert isinstance(value, Text) and not value
        assert value.byte_count == 16384 and value.end - value.start == 16386


def test_new_publications_do_not_rebuild_an_unchanged_execution(archive, monkeypatch):
    service, run, _ = archive
    first = _read(service, run, limit=1)
    original = service.archive.manifest

    def new_turn(row):
        meta = original(row)
        meta["publication_no"] += 1
        return meta

    monkeypatch.setattr(service.archive, "manifest", new_turn)
    monkeypatch.setattr(progressive, "STEP_BYTES", 1)
    result = _read(service, run, cursor=first["next_cursor"])
    assert result["context_nodes"] == first["nodes"]
    assert not service.preparations.pending


@pytest.mark.parametrize("temporary", [False, True])
def test_body_recipes_and_versions_survive_index_round_trip(tmp_path, monkeypatch, temporary):
    from ops.services.trajectory import span_index

    monkeypatch.setattr(span_index, "MEMORY_SPANS", 1 if temporary else 100)
    request_body = json.dumps({"messages": [{"role": "user", "content": BODY}]}, ensure_ascii=False,
                              separators=(",", ":"), sort_keys=True)
    raw = '{"request":' + request_body + ',"response":{"value":1}}'
    service, run = capture(tmp_path, [
        ("root", "AGENT", {"agent.id": "7"}),
        ("model.attempt", "LLM", {"input.value": request_body, "nexent.raw.value": raw}),
    ])
    service.catalog.builtin_agent_ids.return_value = {("t", "7")}
    page = _read(service, run, node_id="model.attempt")
    root, = page["context_nodes"]
    assert (root["agent_version_no"], root["agent_version_name"]) == (1, "V1")
    assert not any(key.startswith("_") for key in root)
    node, = page["nodes"]
    for slot, expected in (("input", request_body), ("raw", raw)):
        ref = node[slot]["content_id"]
        assert service.content(ACTOR, "1", ref)["text"] == expected


def test_index_spills_before_retained_budget_and_renders_only_requested_nodes(tmp_path, mocker):
    from ops.services.trajectory.node_index import SnapshotIndex

    service, run = capture(tmp_path, [("root", "AGENT", {})] + [
        (f"model-{n}", "LLM", {"llm.token_count.total": "2"}) for n in range(2100)
    ])
    service.budget = lambda: Budget(max_retained=4 * 1024 * 1024)
    render = mocker.patch.object(service, "_dto", wraps=service._dto)
    page = _read(service, run, limit=1)
    root, = page["nodes"]
    assert root["model_call_count"] == 2100 and root["usage"]["known"]["total"] == 4200
    assert render.call_count == 1 and root["direct_child_count"] == 2100
    snapshot = next(iter(service.summaries.entries.values()))[1][0]
    assert isinstance(snapshot, SnapshotIndex)
    assert snapshot.position_of("model-2099") == 2100
    mocker.patch.object(progressive, "build_node_steps", side_effect=AssertionError("reparsed archive"))
    last = _read(service, run, snapshot_id=page["snapshot_id"], node_id="model-2099", limit=1)
    assert last["context_nodes"] == [root] and last["next_cursor"] is None
    assert render.call_count == 3
    with pytest.raises(QueryError, match="trajectory_not_found"):
        _read(service, run, node_id="missing")


@pytest.mark.parametrize("finished", [True, False])
def test_expiry_releases_private_indexes_and_preserves_inflight_reads(archive, monkeypatch, finished):
    import sqlite3
    from ops.services.trajectory import dependencies, span_index

    service, run, _ = archive
    monkeypatch.setattr(dependencies, "_service", service)
    monkeypatch.setattr(span_index, "MEMORY_SPANS", 0)
    connections = []
    connect = sqlite3.connect

    def opened(*args, **kwargs):
        connections.append(connect(*args, **kwargs))
        return connections[-1]

    monkeypatch.setattr(sqlite3, "connect", opened)
    if finished:
        service.summaries.ttl = 0
        assert _read(service, run)["root_node_id"] == "root"
        index = next(iter(service.summaries.entries.values()))[1][0]
    else:
        monkeypatch.setattr(progressive, "STEP_BYTES", 4096)
        assert _read(service, run)["preparing"]
        key, entry = next(iter(service.preparations.pending.items()))
        service.preparations.pending[key] = (0, *entry[1:])
        del entry
    connection, = connections
    dependencies.expire_preparations()
    assert not service.summaries.entries and not service.preparations.pending
    if finished:
        assert index.by_id("root")["model_call_count"] == 1
        del index
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_disk_quota_returns_safe_budget_error_and_never_caches_partial_tree(archive, monkeypatch):
    from ops.services.trajectory import span_index

    service, run, _ = archive
    monkeypatch.setattr(span_index, "MEMORY_SPANS", 0)
    monkeypatch.setattr(span_index, "_MAX_PAGES", 2)
    with pytest.raises(QueryError, match="query_budget_exceeded"):
        _read(service, run)
    assert not service.summaries.entries and not service.preparations.pending


def test_projection_can_resume_after_all_source_bytes_were_read(archive, monkeypatch):
    from ops.services.trajectory import span_index

    service, run, path = archive
    monkeypatch.setattr(span_index, "MEMORY_SPANS", 0)
    # Only the soft stop clock advances. The request deadline remains valid.
    timer = Mock()
    timer.monotonic.side_effect = [0, 0, 25, 25]
    monkeypatch.setattr(progressive, "time", timer)
    monkeypatch.setattr(progressive, "STEP_BYTES", path.stat().st_size)
    page = _read(service, run, limit=1)
    assert page["preparing"] and page["processed_bytes"] == page["total_bytes"]
    timer.monotonic.side_effect = None
    timer.monotonic.return_value = 26
    result = _read(service, run, limit=1, resume_cursor=page["resume_cursor"])
    assert result["nodes"][0]["model_call_count"] == 1 and not service.preparations.pending
