# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management owns bounded cursor discovery and shutdown without submission retries."""

import asyncio
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from agentos.errors import (
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from management.services.knowledge_base.ingestion import dispatch as dispatch
from nexent.storage.errors import Conflict, DeadlineExceeded, InvalidInput, OutcomeUnknown, ScopeDenied, Unavailable
from nexent.storage.models import Page


@pytest.fixture
def cycle(monkeypatch):
    # This suite isolates file discovery; parent scheduling has its own component tests.
    monkeypatch.setattr(dispatch, 'dispatch_bases_once', AsyncMock(return_value=(0, None)))
    events = []
    rows = [
        {"file_id": c * 32, "tenant_id": "tenant-" + c, "knowledge_id": knowledge_id,
         "user_id": "user-" + c, 'operation': 'ingest'}
        for knowledge_id, c in enumerate(("a", "b"), start=1)
    ]
    records = Mock()
    records.query.return_value = Page(tuple(rows), "next-page")

    @contextmanager
    def ports(*, context):
        context.remaining()
        try:
            yield records
        finally:
            events.append("closed")

    async def blocking(name, fn, *args, **kwargs):
        assert (
            kwargs.pop("lane") == "data-process"
            and kwargs.pop("owner") == "management.knowledge_base"
        )
        return fn(*args, **kwargs)

    monkeypatch.setattr(dispatch, "ingestion_dispatch_ports", ports)
    monkeypatch.setattr(dispatch, "run_blocking", blocking)
    coordinator = SimpleNamespace(advance=AsyncMock())

    async def advance(*args, **kwargs):
        assert events == ["closed"]

    coordinator.advance.side_effect = advance
    return SimpleNamespace(**locals())


async def test_page_is_closed_before_advance_and_original_actor_is_used(cycle):
    s = cycle
    count, cursor = await dispatch.dispatch_once(
        s.coordinator, stop=Event(), cursor="previous-page"
    )
    assert count == 2 and cursor == "next-page"
    page = s.records.query.call_args.args[2]
    assert page.limit == 100 and page.cursor == "previous-page"
    calls = s.coordinator.advance.call_args_list
    assert [c.args[1].user_id for c in calls] == ["user-a", "user-b"]
    assert [c.args[1].tenant_id for c in calls] == ["tenant-a", "tenant-b"]


async def test_existing_scan_routes_deletion_to_current_request_actor_without_ingesting(cycle, monkeypatch):
    s = cycle
    s.rows[0].update(operation='delete', user_id='deleting-editor')
    deletion = SimpleNamespace(advance=AsyncMock())
    factory = Mock(return_value=deletion)
    monkeypatch.setattr(dispatch, 'default_deletion_coordinator', factory)
    assert await dispatch.dispatch_once(s.coordinator, stop=Event()) == (2, 'next-page')
    factory.assert_called_once_with(s.coordinator)
    args = deletion.advance.call_args.args
    assert args[0] == 'a' * 32 and args[1].user_id == 'deleting-editor' and args[1].tenant_id == 'tenant-a'
    s.coordinator.advance.assert_awaited_once()
    assert s.coordinator.advance.call_args.args[0] == 'b' * 32


async def test_expected_deletion_cas_race_skips_only_that_row(cycle, monkeypatch):
    from management.services.knowledge_base.deletion.journal import DeletionPhaseChanged

    s = cycle
    s.rows[0]['operation'] = 'delete'
    deletion = SimpleNamespace(advance=AsyncMock(side_effect=DeletionPhaseChanged()))
    monkeypatch.setattr(dispatch, 'default_deletion_coordinator', Mock(return_value=deletion))
    assert await dispatch.dispatch_once(s.coordinator, stop=Event()) == (1, 'next-page')
    assert deletion.advance.await_count == s.coordinator.advance.await_count == 1


def test_default_deletion_reuses_existing_cleanse_and_agentos_client():
    ingestion = dispatch.default_coordinator()
    deletion = dispatch.default_deletion_coordinator(ingestion)
    assert deletion.cleanse is ingestion.cleanse and deletion.client is ingestion.client


async def test_serve_preserves_cursor_then_wraps_without_replaying_submit(cycle):
    s = cycle
    stop = Event()
    s.records.query.side_effect = [
        Page((s.rows[0],), "page-two"),
        Page((s.rows[1],), None),
        Page((s.rows[0],), None),
    ]
    advances = 0

    async def advance(file_id, actor, *, context):
        nonlocal advances
        advances += 1
        if advances == 3:
            stop.set()

    s.coordinator.advance.side_effect = advance
    await dispatch.serve(s.coordinator, stop=stop, poll_seconds=0.01)
    assert [call.args[2].cursor for call in s.records.query.call_args_list] == [
        None,
        "page-two",
        None,
    ]


@pytest.mark.parametrize("error", [Unavailable(), DeadlineExceeded()])
async def test_file_discovery_resumes_after_transient_failure(cycle, error):
    stop = Event()
    cycle.records.query.side_effect = [error, Page(tuple(cycle.rows[:1]), None)]
    cycle.coordinator.advance.side_effect = lambda *args, **kwargs: stop.set()
    await asyncio.wait_for(dispatch.serve(cycle.coordinator, stop=stop, poll_seconds=0.01), timeout=1)
    assert cycle.records.query.call_count == 2
    cycle.coordinator.advance.assert_awaited_once()


async def test_base_deletion_runs_while_another_base_is_ingesting(cycle, monkeypatch):
    stop = Event()
    ingesting = asyncio.Event()
    deleting = asyncio.Event()

    async def ingest(*args, **kwargs):
        ingesting.set()
        await deleting.wait()
        stop.set()

    async def delete(*args, **kwargs):
        await ingesting.wait()
        deleting.set()
        return 1, None

    cycle.coordinator.advance.side_effect = ingest
    monkeypatch.setattr(dispatch, 'dispatch_bases_once', delete)
    await asyncio.wait_for(dispatch.serve(cycle.coordinator, stop=stop, poll_seconds=0.01), timeout=1)
    assert deleting.is_set()


@pytest.mark.parametrize(
    "error", [Unavailable(), Conflict(), OutcomeUnknown()]
)
async def test_failure_ends_dispatch_without_retry_or_next_file(cycle, error):
    cycle.rows[1]["knowledge_id"] = cycle.rows[0]["knowledge_id"]
    cycle.coordinator.advance.side_effect = error
    with pytest.raises(type(error)):
        await dispatch.serve(cycle.coordinator, stop=Event())
    cycle.coordinator.advance.assert_awaited_once()
    cycle.records.query.assert_called_once()


@pytest.mark.parametrize("error", [
    DeadlineExceeded(),
    RuntimeServiceTimeoutError(),
    RuntimeServiceUnavailableError(),
    RuntimeUpstreamError(503, b"", {}),
])
async def test_ingestion_transport_failure_allows_next_file(cycle, error):
    cycle.coordinator.advance.side_effect = [error, None]
    assert await dispatch.dispatch_once(cycle.coordinator, stop=Event()) == (1, "next-page")
    assert cycle.coordinator.advance.await_count == 2


async def test_stopped_dispatch_does_not_open_storage(cycle):
    stop = Event()
    stop.set()
    assert await dispatch.dispatch_once(
        cycle.coordinator, stop=stop, cursor="cursor"
    ) == (0, "cursor")
    cycle.records.query.assert_not_called()


async def test_lifespan_cancels_owned_task_and_preserves_other_required_tasks(cycle):
    marker = object()
    app = SimpleNamespace(state=SimpleNamespace(required_background_tasks=(marker,)))
    started, stopped = asyncio.Event(), asyncio.Event()

    async def advance(file_id, actor, *, context):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            assert context.cancelled.is_set()
            stopped.set()

    cycle.coordinator.advance.side_effect = advance
    async with dispatch.ingestion_lifespan(
        app, enabled=True, coordinator=cycle.coordinator
    ):
        await asyncio.wait_for(started.wait(), 1)
        owned = app.state.required_background_tasks[-1]
        assert owned.get_name() == "management-knowledge-ingestion"
    assert stopped.is_set() and owned.done()
    assert app.state.required_background_tasks == (marker,)


async def test_disabled_lifespan_does_not_construct_coordinator(cycle, monkeypatch):
    factory = Mock(side_effect=AssertionError("disabled"))
    monkeypatch.setattr(dispatch, "default_coordinator", factory)
    app = SimpleNamespace(state=SimpleNamespace())
    async with dispatch.ingestion_lifespan(app, enabled=False):
        await asyncio.sleep(0)
    factory.assert_not_called()
    cycle.records.query.assert_not_called()


async def test_failed_task_stays_failed_and_logs_only_exception_type(cycle, caplog):
    app = SimpleNamespace(state=SimpleNamespace())
    cycle.rows[1]["knowledge_id"] = cycle.rows[0]["knowledge_id"]
    cycle.coordinator.advance.side_effect = RuntimeError("private-source-token")
    with caplog.at_level("WARNING"):
        async with dispatch.ingestion_lifespan(
            app, enabled=True, coordinator=cycle.coordinator
        ):
            (task,) = app.state.required_background_tasks
            await asyncio.wait({task}, timeout=1)
            await asyncio.sleep(0)
            assert task.done() and isinstance(task.exception(), RuntimeError)
            cycle.coordinator.advance.assert_awaited_once()
    assert (
        "knowledge_ingestion_dispatch_failed" in caplog.text
        and "private-source-token" not in caplog.text
    )


async def test_failed_discovery_logs_the_record_store_operation_id(cycle, monkeypatch, caplog):
    error = Unavailable(operation_id="knowledge-base-discovery-test")
    monkeypatch.setattr(dispatch, "dispatch_bases_once", AsyncMock(side_effect=error))
    app = SimpleNamespace(state=SimpleNamespace())
    async with dispatch.ingestion_lifespan(app, enabled=True, coordinator=cycle.coordinator):
        (task,) = app.state.required_background_tasks
        await asyncio.wait({task}, timeout=1)
        await asyncio.sleep(0)
        assert task.exception() is error
    assert "knowledge_ingestion_dispatch_failed task=management-knowledge-ingestion" in caplog.text
    assert "exception_type=Unavailable operation_id=knowledge-base-discovery-test uptime_ms=" in caplog.text


def test_default_coordinator_uses_shared_parser_version_and_agentos_transport(
    monkeypatch,
):
    from contracts.constants import environment

    monkeypatch.setattr(environment, "RUNTIME_SERVICE_URL", "http://runtime:5014")
    coordinator = dispatch.default_coordinator()
    assert (
        coordinator.cleanse.parser_version
        == environment.KNOWLEDGE_CLEANSE_PARSER_VERSION
    )
    assert coordinator.cleanse.parser_version == environment.APP_VERSION + "-cleanse-v2"
    assert coordinator.client.runtime_url == "http://runtime:5014"


async def test_failed_dispatch_makes_ready_unavailable_but_keeps_liveness(cycle):
    import httpx
    from fastapi import FastAPI

    from web.server.health import install_health_contract

    app = FastAPI()
    install_health_contract(app)
    cycle.coordinator.advance.side_effect = Unavailable()
    async with dispatch.ingestion_lifespan(
        app, enabled=True, coordinator=cycle.coordinator
    ):
        (task,) = app.state.required_background_tasks
        await asyncio.wait({task}, timeout=1)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fixture"
        ) as client:
            assert (await client.get("/health/ready")).status_code == 503
            assert (await client.get("/health/live")).status_code == 200


async def test_failed_document_cleanup_keeps_management_ready(cycle, monkeypatch, caplog):
    import httpx
    from fastapi import FastAPI

    from web.server.health import install_health_contract

    cycle.rows[0]["operation"] = "delete"
    deletion = SimpleNamespace(advance=AsyncMock(side_effect=InvalidInput()))
    monkeypatch.setattr(dispatch, "default_deletion_coordinator", Mock(return_value=deletion))
    processed = asyncio.Event()

    async def advance(*args, **kwargs):
        processed.set()

    cycle.coordinator.advance.side_effect = advance
    app = FastAPI()
    install_health_contract(app)
    async with dispatch.ingestion_lifespan(app, enabled=True, coordinator=cycle.coordinator):
        await asyncio.wait_for(processed.wait(), timeout=1)
        (task,) = app.state.required_background_tasks
        assert not task.done()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
            assert (await client.get("/health/ready")).status_code == 200
        assert "knowledge_deletion_dispatch_item_failed" in caplog.text
        assert deletion.advance.await_count == 1
        assert cycle.coordinator.advance.call_args.args[0] == cycle.rows[1]["file_id"]


@pytest.mark.parametrize("error", [ScopeDenied(), RuntimeUpstreamError(403, b"", {})])
async def test_ingestion_denied_after_discovery_leaves_base_cleanup_running(cycle, monkeypatch, caplog, error):
    import httpx
    from fastapi import FastAPI

    from web.server.health import install_health_contract

    denied = asyncio.Event()
    cleanup_ran = asyncio.Event()

    async def ingest(file_id, actor, *, context):
        if file_id == cycle.rows[0]['file_id']:
            denied.set()
            raise error

    async def cleanup(*args, **kwargs):
        await denied.wait()
        cleanup_ran.set()
        return 1, None

    cycle.coordinator.advance.side_effect = ingest
    monkeypatch.setattr(dispatch, 'dispatch_bases_once', cleanup)
    app = FastAPI()
    install_health_contract(app)
    async with dispatch.ingestion_lifespan(app, enabled=True, coordinator=cycle.coordinator):
        await asyncio.wait_for(cleanup_ran.wait(), timeout=1)
        (task,) = app.state.required_background_tasks
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture') as client:
            assert (await client.get('/health/ready')).status_code == 200
        assert not task.done()
        assert cycle.coordinator.advance.await_count == 2
        assert 'knowledge_ingestion_dispatch_authorization_denied' in caplog.text


@pytest.mark.parametrize("seconds", [True, 0, -1, float("nan"), float("inf"), 31])
async def test_invalid_poll_does_not_open_storage(cycle, seconds):
    from nexent.storage.errors import InvalidInput

    with pytest.raises(InvalidInput):
        await dispatch.serve(cycle.coordinator, stop=Event(), poll_seconds=seconds)
    cycle.records.query.assert_not_called()


async def test_phase_race_skips_one_item_without_retry_and_advances_the_next(cycle):
    from management.services.knowledge_base.ingestion.journal import (
        IngestionPhaseChanged,
    )

    cycle.coordinator.advance.side_effect = [IngestionPhaseChanged(), None]
    count, cursor = await dispatch.dispatch_once(cycle.coordinator, stop=Event())
    assert count == 1 and cursor == "next-page"
    assert [call.args[0] for call in cycle.coordinator.advance.call_args_list] == [
        "a" * 32,
        "b" * 32,
    ]
