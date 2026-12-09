# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Only admitted pending ingestion exposes minimal cross-tenant scheduling identities."""

import pytest
import sqlalchemy as sa
from nexent.storage.errors import InvalidInput, ScopeDenied
from nexent.storage.models import FieldPatch, PageRequest, RecordQuery, Sort

from infrastructure.rdb import knowledge_ingestion_dispatch as dispatch
from infrastructure.rdb.knowledge_ingestion_dispatch import (
    DATASET,
    bind_ingestion_dispatch,
)
from test.backend.infrastructure.test_knowledge_ingestion_records import (
    records,  # noqa: F401
)
from test.backend.services.test_cleanse_jobs import context
from test.backend.services.test_knowledge_deletion_contract import (
    intent as deletion_intent,
)
from test.backend.services.test_knowledge_ingestion_contract import intent


@pytest.fixture(autouse=True)
def dispatch_bases(records, monkeypatch):
    _, engine, _ = records
    bases = sa.Table(
        'dispatch_bases', sa.MetaData(),
        sa.Column('knowledge_id', sa.Integer),
        sa.Column('tenant_id', sa.String),
        sa.Column('deletion_request', sa.JSON(none_as_null=True)),
    )
    bases.create(engine)
    monkeypatch.setattr(dispatch, 'knowledge', bases)
    return bases


@pytest.mark.parametrize('status,stage', [
    ('UPLOADED', 'INGEST_ACCEPTED'),
    ('PROCESSING', 'CLEANSE_PENDING'),
    ('FORWARDING', 'RUNTIME_SUBMITTING'),
])
def test_base_deletion_stops_ingestion_but_keeps_file_cleanup_discoverable(records, dispatch_bases, status, stage):
    _, engine, files = records
    with engine.begin() as connection:
        connection.execute(dispatch_bases.insert(), [
            {'knowledge_id': 1, 'tenant_id': 'tenant-a', 'deletion_request': {'phase': 'files'}},
            {'knowledge_id': 2, 'tenant_id': 'tenant-a', 'deletion_request': None},
        ])
        connection.execute(files.update().values(
            ingestion_request=intent().model_dump(mode='json'), status=status, stage=stage,
        ))
        row = dict(connection.execute(files.select()).mappings().one())
        other = intent(file_id='c' * 32, knowledge_id=2)
        connection.execute(files.insert(), {**row, 'file_id': other.file_id, 'knowledge_id': other.knowledge_id,
                                            'ingestion_request': other.model_dump(mode='json')})

    discover = bind_ingestion_dispatch(engine)
    try:
        query = RecordQuery()
        page = PageRequest()
        assert [row['knowledge_id'] for row in discover.query(DATASET, query, page, context=context()).items] == [2]
        with engine.begin() as connection:
            connection.execute(files.update().where(files.c.knowledge_id == 1).values(
                status='DELETE_REQUESTED', stage='DELETE_ACCEPTED',
                deletion_request=deletion_intent(user_id='deleting-editor').model_dump(mode='json'),
            ))
        rows = discover.query(DATASET, query, page, context=context()).items
        assert {(row['knowledge_id'], row['operation']) for row in rows} == {(1, 'delete'), (2, 'ingest')}
        assert next(row['user_id'] for row in rows if row['knowledge_id'] == 1) == 'deleting-editor'
    finally:
        discover.close()


def test_discovery_is_minimal_read_only_and_preserves_original_actor(records):  # noqa: F811
    _, engine, table = records
    value = intent()
    with engine.begin() as conn:
        conn.execute(
            table.update().values(
                ingestion_request=value.model_dump(mode="json"), stage="INGEST_ACCEPTED"
            )
        )
    discover = bind_ingestion_dispatch(engine)
    try:
        page = discover.query(DATASET, RecordQuery(), PageRequest(), context=context())
        assert len(page.items) == 1
        row = page.items[0]
        assert row["file_id"] == value.file_id and row["tenant_id"] == "tenant-a"
        assert row["user_id"] == "user-a"
        assert row["knowledge_id"] == value.knowledge_id
        assert row['operation'] == 'ingest'
        assert set(row) == {
            "file_id",
            "tenant_id",
            "knowledge_id",
            "user_id",
            "create_time",
            "update_time",
            "created_by",
            "updated_by",
            "delete_flag",
            'operation',
        }
        with pytest.raises(InvalidInput):
            discover.query(
                DATASET,
                RecordQuery(fields=("ingestion_request",)),
                PageRequest(),
                context=context(),
            )
        with pytest.raises(ScopeDenied):
            discover.patch(
                DATASET,
                value.file_id,
                FieldPatch(set_values={"user_id": "foreign"}),
                context=context(),
            )
    finally:
        discover.close()


@pytest.mark.parametrize('status,stage', [
    ('UPLOADING', 'SOURCE_UPLOAD'), ('UPLOADING', 'SOURCE_CONFIRMED'), ('UPLOADING', 'SOURCE_ACCOUNTED'),
    ('UPLOADING', 'SOURCE_REVIEW'), ('UPLOADED', 'UPLOAD'),
    ('DELETE_REQUESTED', 'DELETE_ACCEPTED'), ('DELETE_REQUESTED', 'DELETE_RUNTIME_SUBMITTING'),
    ('DELETE_REQUESTED', 'DELETE_RUNTIME_PENDING'), ('DELETE_REQUESTED', 'DELETE_CLEANSE_PENDING'),
    ('DELETE_REQUESTED', 'DELETE_SOURCE_PENDING'), ('DELETE_REQUESTED', 'DELETE_SOURCE_DELETING'),
    ('COMPLETED', 'DELETE_ACCEPTED'), ('COMPLETED', 'DELETE_SOURCE_DELETING'),
])
def test_delete_discovery_uses_original_deleting_editor_and_hides_payload(records, status, stage):  # noqa: F811
    _, engine, table = records
    value = deletion_intent(user_id='editor-b', scope='source_only' if status == 'COMPLETED' else 'full')
    with engine.begin() as connection:
        connection.execute(table.update().values(status=status, stage=stage, ingestion_request=intent().model_dump(mode='json'),
                                                 deletion_request=value.model_dump(mode='json'), created_by='uploader-a'))
    discover = bind_ingestion_dispatch(engine)
    try:
        (row,) = discover.query(DATASET, RecordQuery(), PageRequest(), context=context()).items
        assert row['operation'] == 'delete' and row['user_id'] == 'editor-b' and row['tenant_id'] == 'tenant-a'
        assert not {'ingestion_request', 'deletion_request', 'source_revision', 'source_sha256'} & row.keys()
        with pytest.raises(ScopeDenied):
            discover.patch(DATASET, row['file_id'], FieldPatch(set_values={'operation': 'ingest'}), context=context())
    finally:
        discover.close()


@pytest.mark.parametrize('status,stage', [('DELETED', 'DELETE_DONE'), ('COMPLETED', 'SOURCE_DELETED'), ('FAILED', 'FAILED')])
def test_terminal_deletions_are_not_rediscovered_as_ingestion(records, status, stage):  # noqa: F811
    _, engine, table = records
    with engine.begin() as connection:
        connection.execute(table.update().values(status=status, stage=stage, deletion_request=deletion_intent().model_dump(mode='json'),
                                                 ingestion_request=intent().model_dump(mode='json')))
    discover = bind_ingestion_dispatch(engine)
    try:
        assert not discover.query(DATASET, RecordQuery(), PageRequest(), context=context()).items
    finally:
        discover.close()


@pytest.mark.parametrize(
    "changes",
    [
        {"ingestion_request": None},
        {"delete_flag": "Y"},
        {"status": "FAILED", "stage": "FAILED"},
        {"status": "COMPLETED", "stage": "COMPLETE"},
        {"status": "DELETE_REQUESTED"},
        {"status": "UPLOADING"},
        {"stage": "PROCESS"},
    ],
)
def test_discovery_excludes_unadmitted_terminal_deleted_and_legacy_stages(
    records, changes  # noqa: F811
):
    _, engine, table = records
    values = {
        "ingestion_request": intent().model_dump(mode="json"),
        "stage": "INGEST_ACCEPTED",
        **changes,
    }
    with engine.begin() as conn:
        conn.execute(table.update().values(**values))
    discover = bind_ingestion_dispatch(engine)
    try:
        assert not discover.query(
            DATASET, RecordQuery(), PageRequest(), context=context()
        ).items
    finally:
        discover.close()


def test_pending_pages_reach_other_tenants_without_mutating_old_pending_rows(records):  # noqa: F811
    _, engine, table = records
    with engine.begin() as conn:
        template = dict(conn.execute(table.select()).mappings().one())
        conn.execute(table.delete())
        for number in range(105):
            file_id = format(number, "032x")
            actor = "user-a" if number < 100 else "user-b"
            value = intent(file_id=file_id, user_id=actor)
            conn.execute(
                table.insert().values(
                    **{
                        **template,
                        "file_id": file_id,
                        "tenant_id": "tenant-a" if number < 100 else "tenant-b",
                        "ingestion_request": value.model_dump(mode="json"),
                        "stage": "CLEANSE_PENDING",
                        "status": "PROCESSING",
                    }
                )
            )
    discover = bind_ingestion_dispatch(engine)
    try:
        query = RecordQuery(order_by=(Sort("file_id"),))
        first = discover.query(
            DATASET, query, PageRequest(limit=100), context=context()
        )
        assert len(first.items) == 100 and first.next_cursor
        second = discover.query(
            DATASET,
            query,
            PageRequest(limit=100, cursor=first.next_cursor),
            context=context(),
        )
        assert len(second.items) == 5 and second.next_cursor is None
        assert {row["tenant_id"] for row in second.items} == {"tenant-b"}
        assert {row["user_id"] for row in second.items} == {"user-b"}
    finally:
        discover.close()
