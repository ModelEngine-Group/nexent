# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The existing lifespan advances parent pages with a separate cursor and no restart."""

from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from management.services.knowledge_base.ingestion import dispatch as dispatch
from nexent.storage.errors import InvalidInput, ScopeDenied
from nexent.storage.models import Page


@pytest.fixture
def discovery(monkeypatch):
    events = []
    records = SimpleNamespace(query=Mock(return_value=Page(({
        'knowledge_id': 2, 'index_name': 'private', 'tenant_id': 'target', 'user_id': 'admin',
        'owner_user_id': 'owner', 'purpose': 'tenant_deletion', 'cleanup_kind': 'owner'},), 'base-next')))

    @contextmanager
    def ports(*, context):
        try:
            yield records
        finally:
            events.append('closed')

    async def blocking(name, fn, **kwargs):
        assert kwargs == {'lane': 'data-process', 'owner': 'management.knowledge_base'}
        return fn()

    async def advance(*args, **kwargs):
        assert events == ['closed']

    selected = SimpleNamespace(request_owner_cleanup=AsyncMock(side_effect=advance))
    monkeypatch.setattr(dispatch, 'base_dispatch_ports', ports)
    monkeypatch.setattr(dispatch, 'run_blocking', blocking)
    monkeypatch.setattr(dispatch, 'default_base_deletion_coordinator', Mock(return_value=selected))
    return SimpleNamespace(**locals())


async def test_parent_page_closes_storage_before_rpc_and_preserves_issuer(discovery):
    assert await dispatch.dispatch_bases_once(object(), stop=Event(), cursor='prior') == (1, 'base-next')
    assert discovery.events == ['closed']
    assert discovery.records.query.call_args.args[2].cursor == 'prior'
    args, kwargs = discovery.selected.request_owner_cleanup.call_args
    assert args[:2] == ('private', 'owner')
    assert args[2].user_id == 'admin' and args[2].tenant_id == 'target'
    assert kwargs['purpose'] == 'tenant_deletion'


async def test_stopped_parent_discovery_has_no_storage_or_rpc(discovery):
    stop = Event()
    stop.set()
    assert await dispatch.dispatch_bases_once(object(), stop=stop, cursor='prior') == (0, 'prior')
    discovery.records.query.assert_not_called()


@pytest.mark.parametrize("error", [ScopeDenied(), InvalidInput()])
async def test_parent_cleanup_error_is_logged_and_does_not_block_next_base(discovery, caplog, error):
    first, = discovery.records.query.return_value.items
    later = {**first, "knowledge_id": 3, "index_name": "another"}
    discovery.records.query.return_value = Page((first, later), "base-next")
    cleanup = discovery.selected.request_owner_cleanup
    cleanup.side_effect = [error, None]

    assert await dispatch.dispatch_bases_once(object(), stop=Event()) == (1, "base-next")
    assert [call.args[0] for call in cleanup.await_args_list] == ["private", "another"]
    assert "knowledge_base_cleanup_dispatch_item_failed knowledge_id=2" in caplog.text


async def test_base_scan_recovers_without_stopping_file_dispatch(discovery, monkeypatch):
    import asyncio
    from nexent.storage.errors import Unavailable

    stop = Event()
    files = AsyncMock(return_value=(0, None))
    monkeypatch.setattr(dispatch, "dispatch_once", files)
    discovery.records.query.side_effect = [Unavailable(), discovery.records.query.return_value]
    discovery.selected.request_owner_cleanup.side_effect = lambda *a, **kw: stop.set()
    await asyncio.wait_for(dispatch.serve(object(), stop=stop, poll_seconds=0.01), 1)
    assert discovery.records.query.call_count == 2
    assert files.await_count >= 1
    discovery.selected.request_owner_cleanup.assert_awaited_once()


async def test_single_lifespan_loop_keeps_both_cursors_without_starvation(monkeypatch):
    stop, files, bases = Event(), [], []

    async def file_page(root, *, stop, cursor):
        files.append(cursor)
        return 100, 'file-next'

    async def base_page(root, *, stop, cursor):
        bases.append(cursor)
        if len(bases) == 2:
            stop.set()
        return 100, 'base-next'

    monkeypatch.setattr(dispatch, 'dispatch_once', file_page)
    monkeypatch.setattr(dispatch, 'dispatch_bases_once', base_page)
    await dispatch.serve(object(), stop=stop, poll_seconds=0.01)
    assert files == [None, 'file-next'] and bases == [None, 'base-next']


async def test_shared_parent_uses_distinct_tenant_entry_without_owner_impersonation(discovery):
    discovery.records.query.return_value = Page(({'knowledge_id': 2, 'index_name': 'shared', 'tenant_id': 'target',
        'user_id': 'admin', 'owner_user_id': None, 'purpose': 'tenant_deletion', 'cleanup_kind': 'tenant'},))
    discovery.selected.request_tenant_cleanup = AsyncMock()
    assert await dispatch.dispatch_bases_once(object(), stop=Event()) == (1, None)
    args = discovery.selected.request_tenant_cleanup.call_args.args
    assert args[0] == 'shared' and args[1].user_id == 'admin' and args[1].tenant_id == 'target'
    discovery.selected.request_owner_cleanup.assert_not_awaited()


async def test_ordinary_parent_resumes_existing_id_as_original_editor(discovery):
    first, = discovery.records.query.return_value.items
    discovery.records.query.return_value = Page((
        {**first, 'cleanup_kind': 'ordinary', 'purpose': None, 'owner_user_id': None},
    ))
    discovery.selected.resume_request = AsyncMock()
    assert await dispatch.dispatch_bases_once(object(), stop=Event()) == (1, None)
    (index, knowledge_id, actor), _ = discovery.selected.resume_request.await_args
    assert (index, knowledge_id, actor.user_id, actor.tenant_id) == ('private', 2, 'admin', 'target')
    discovery.selected.request_owner_cleanup.assert_not_awaited()
