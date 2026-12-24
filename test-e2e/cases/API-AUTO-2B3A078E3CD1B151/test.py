# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise deletion races across real Management and PostgreSQL transactions."""

from time import monotonic
from uuid import uuid4

import psycopg2
import pytest
import sqlalchemy as sa
from agentos.knowledge.protocol import KnowledgeJobState
from contracts.knowledge.cleanse import KnowledgeCleanseState
from contracts.knowledge.ingestion import INGESTION_DATASET, KnowledgeIngestionIntent
from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle
from infrastructure.rdb.knowledge_ingestion import bind_ingestion_records
from local_auth import disposable_database
from management.services.knowledge_base.ingestion.journal import IngestionJournal
from nexent.storage.errors import Conflict
from nexent.storage.models import FieldPatch, OperationContext, Revision, StorageScope

pytestmark = [pytest.mark.case_id("API-AUTO-2B3A078E3CD1B151"), pytest.mark.stage("D3")]


def context():
    return OperationContext("delete-race-" + uuid4().hex, monotonic() + 15)


@pytest.fixture
def store():
    with disposable_database() as dsn:
        engine = sa.create_engine("postgresql+psycopg2://", creator=lambda: psycopg2.connect(dsn))
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql("CREATE SCHEMA nexent")
                KnowledgeFileLifecycle.__table__.create(conn)
            scope = StorageScope("management", "tenant-a", "owner", {INGESTION_DATASET})
            records = bind_ingestion_records(scope, engine)
            try:
                yield engine, records
            finally:
                records.close()
        finally:
            engine.dispose()


@pytest.mark.parametrize("phase", ["accepted", "cleanse", "runtime"])
def test_delete_fences_inflight_work(store, phase):
    engine, records = store
    journal = IngestionJournal(records)
    intent = KnowledgeIngestionIntent(
        knowledge_id=1, file_id=uuid4().hex, file_version=0, user_id="owner", attempt=1,
        source={"space": "files", "key": "owned.txt", "version": "v1", "sha256": "a" * 64},
        filename="owned.txt", parser_version="parser-v1", embedding_model={"model_id": 2, "revision": "v1"},
        chunking_strategy="basic",
    )
    table = KnowledgeFileLifecycle.__table__
    with engine.begin() as conn:
        conn.execute(table.insert().values(
            file_id=intent.file_id, tenant_id="tenant-a", knowledge_id=1, index_name="kb-owned",
            original_filename=intent.filename, source_generation=0, source_space="files",
            source_key=intent.source.key, source_revision="v1", source_sha256="a" * 64,
            status="UPLOADED", stage="UPLOAD", processing_attempt=0, version=1, delete_flag="N",
        ))
    row = journal.admit(intent, journal.record(intent.file_id, context=context()), context=context())
    if phase != "accepted":
        row = journal.begin_cleanse(row, context=context())
        child = KnowledgeCleanseState(**intent._reference(), job_id=row["process_task_id"],
                                      status="completed", artifact=intent.source)
    if phase == "runtime":
        row, _ = journal.begin_runtime(row, child, context=context())
        result = KnowledgeJobState(**intent._reference(), job_id=row["forward_task_id"], status="completed")

    # A separate transaction wins while the worker still holds the preceding revision.
    receipt = records.patch(INGESTION_DATASET, intent.file_id, FieldPatch(set_values={"status": "DELETE_REQUESTED"}),
                            expected=Revision(str(row["version"])), context=context())
    assert receipt.matched
    fenced = journal.record(intent.file_id, context=context())
    assert fenced["status"] == "DELETE_REQUESTED" and fenced["version"] == row["version"] + 1
    with pytest.raises(Conflict):
        if phase == "accepted":
            journal.begin_cleanse(row, context=context())
        elif phase == "cleanse":
            journal.begin_runtime(row, child, context=context())
        else:
            journal.observe_runtime(row, result, context=context())
    with pytest.raises(Conflict):
        journal.admit(intent, fenced, context=context())
    assert journal.record(intent.file_id, context=context()) == fenced
    assert not fenced["completed_at"] and not fenced["processed_chunks"]
    assert fenced["source_key"] == intent.source.key
    if phase != "runtime":
        assert not fenced["forward_task_id"]
