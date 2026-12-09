# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Only admitted PRIVATE commands whose target identity is disabled are discoverable."""

from contextlib import closing

import pytest
import sqlalchemy as sa
from nexent.storage.errors import InvalidInput, ScopeDenied
from nexent.storage.models import FieldPatch, PageRequest, RecordQuery

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb import knowledge_base_dispatch as module
from test.backend.infrastructure.test_record_store import context


@pytest.fixture
def pending(monkeypatch):
    metadata = sa.MetaData()
    knowledge = sa.Table('kb', metadata, sa.Column('knowledge_id', sa.Integer, primary_key=True),
        *(sa.Column(name, sa.String) for name in ('tenant_id', 'index_name', 'knowledge_name', 'created_by', 'updated_by',
                                                 'ingroup_permission', 'knowledge_sources', 'delete_flag')),
        sa.Column('deletion_request', sa.JSON))
    accounts = sa.Table('accounts', metadata, sa.Column('id', sa.Integer, primary_key=True),
                        sa.Column('user_id', sa.String), sa.Column('delete_flag', sa.String))
    memberships = sa.Table('members', metadata, sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('user_id', sa.String), sa.Column('tenant_id', sa.String), sa.Column('delete_flag', sa.String))
    monkeypatch.setattr(module, 'knowledge', knowledge)
    monkeypatch.setattr(module, 'accounts', accounts)
    monkeypatch.setattr(module, 'memberships', memberships)
    engine = sa.create_engine('sqlite://')
    metadata.create_all(engine)
    value = {'schema_version': 1, 'knowledge_id': 1, 'index_name': 'private', 'user_id': 'admin', 'phase': 'files',
             'owner_cleanup': {'owner_user_id': 'owner', 'purpose': 'user_deletion', 'actor_tenant_id': 'operator'}}
    with engine.begin() as conn:
        conn.execute(knowledge.insert(), {'knowledge_id': 1, 'tenant_id': 'target', 'index_name': 'private', 'created_by': 'owner',
            'updated_by': 'admin', 'ingroup_permission': 'PRIVATE', 'knowledge_sources': 'elasticsearch', 'delete_flag': 'N',
            'deletion_request': value})
        conn.execute(accounts.insert(), {'id': 1, 'user_id': 'owner', 'delete_flag': 'Y'})
        conn.execute(memberships.insert(), {'id': 1, 'user_id': 'owner', 'tenant_id': 'target', 'delete_flag': 'Y'})
    records = module.bind_base_dispatch(engine)
    try:
        yield records, engine, knowledge, accounts, memberships, value
    finally:
        records.close()
        engine.dispose()


def test_disabled_owner_preserves_actual_issuer_and_only_minimum_dispatch_fields(pending):
    records, *_ = pending
    (row,) = records.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items
    assert row == {'knowledge_id': 1, 'tenant_id': 'target', 'index_name': 'private', 'user_id': 'admin',
                       'owner_user_id': 'owner', 'purpose': 'user_deletion', 'delete_flag': 'N', 'cleanup_kind': 'owner'}
    with pytest.raises(ScopeDenied):
        records.patch(module.DATASET, 1, FieldPatch(set_values={'user_id': 'owner'}), context=context())
    with pytest.raises(InvalidInput):
        records.query(module.DATASET, RecordQuery(fields=('deletion_request',)), PageRequest(), context=context())


@pytest.mark.parametrize('kind', ['account', 'membership'])
def test_live_or_ambiguous_target_does_not_start_before_identity_revocation(pending, kind):
    records, engine, _, accounts, memberships, _ = pending
    table = accounts if kind == 'account' else memberships
    with engine.begin() as conn:
        conn.execute(table.update().values(delete_flag='N'))
    assert not records.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items


@pytest.mark.parametrize('kind', ['account', 'membership'])
def test_additional_live_identity_prevents_background_execution(pending, kind):
    records, engine, _, accounts, memberships, _ = pending
    table = accounts if kind == 'account' else memberships
    values = {'id': 2, 'user_id': 'owner', 'delete_flag': 'N'}
    if kind == 'membership':
        values['tenant_id'] = 'target'
    with engine.begin() as conn:
        conn.execute(table.insert().values(**values))
    assert not records.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items


@pytest.mark.parametrize('changes', [
    {'phase': 'deleted'}, {'user_id': None}, {'knowledge_id': 2},
    {'owner_cleanup': {'owner_user_id': 'foreign', 'purpose': 'user_deletion'}},
    {'owner_cleanup': {'owner_user_id': 'owner', 'purpose': 'arbitrary'}},
])
def test_terminal_unadmitted_or_wrong_scope_is_not_discovered(pending, changes):
    records, engine, knowledge, _, _, value = pending
    with engine.begin() as conn:
        conn.execute(knowledge.update().values(deletion_request={**value, **changes}))
    assert not records.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items


@pytest.mark.parametrize('live_member', [False, True])
def test_tenant_scope_waits_for_bulk_member_revocation_without_needing_creator_identity(pending, live_member):
    records, engine, knowledge, _, memberships, value = pending
    value = {**value, 'owner_cleanup': None, 'tenant_cleanup': {'actor_tenant_id': 'operator'}}
    with engine.begin() as conn:
        conn.execute(knowledge.update().values(created_by='long-departed', ingroup_permission='EDIT', deletion_request=value))
        if live_member:
            conn.execute(memberships.update().values(delete_flag='N'))
    page = records.query(module.DATASET, RecordQuery(), PageRequest(), context=context())
    if live_member:
        assert not page.items
    else:
        (row,) = page.items
        assert row['cleanup_kind'] == 'tenant' and row['user_id'] == 'admin' and row['tenant_id'] == 'target'
        assert row['owner_user_id'] is None and row['purpose'] == 'tenant_deletion'


def test_ordinary_intent_can_be_dispatched_and_only_issuer_reads_its_receipt(pending):
    records, engine, knowledge, _, _, value = pending
    ordinary = {**value, 'owner_cleanup': None, 'tenant_cleanup': None}
    with engine.begin() as conn:
        conn.execute(knowledge.update().values(deletion_request=ordinary))
    row, = records.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items
    assert row['cleanup_kind'] == 'ordinary' and row['user_id'] == 'admin' and row['purpose'] is None

    with engine.begin() as conn:
        conn.execute(knowledge.update().values(delete_flag='Y', deletion_request={**ordinary, 'phase': 'deleted'}))
    assert not records.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items
    for user, tenant, expected in [('admin', 'target', 'deleted'), ('owner', 'target', None), ('admin', 'other', None)]:
        receipt = module.bind_base_deletion_status(ServicePrincipal(user, tenant), engine)
        try:
            row = receipt.get(module.STATUS, 1, context=context())
            assert (row['phase'] if row is not None else None) == expected
        finally:
            receipt.close()


def test_blocked_deletion_is_visible_only_to_its_issuer_during_backoff(pending, monkeypatch):
    _, engine, knowledge, _, _, value = pending
    snapshot = {**value, 'owner_cleanup': None, 'block_reason': 'authorization', 'next_attempt_at': 200}
    with engine.begin() as conn:
        conn.execute(knowledge.update().values(deletion_request=snapshot, knowledge_name='Fixture name'))
    monkeypatch.setattr(module, 'time', lambda: 100)
    with closing(module.bind_base_dispatch(engine)) as waiting:
        assert not waiting.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items
    for actor, expected in ((ServicePrincipal('admin', 'target'), True), (ServicePrincipal('owner', 'target'), False)):
        with closing(module.bind_base_deletion_status(actor, engine, include_name=True)) as status:
            rows = status.query(module.STATUS, RecordQuery(), PageRequest(), context=context()).items
            assert bool(rows) is expected
            if rows:
                assert rows[0]['block_reason'] == 'authorization' and rows[0]['display_name'] == 'Fixture name'
    monkeypatch.setattr(module, 'time', lambda: 201)
    with closing(module.bind_base_dispatch(engine)) as ready:
        assert len(ready.query(module.DATASET, RecordQuery(), PageRequest(), context=context()).items) == 1
