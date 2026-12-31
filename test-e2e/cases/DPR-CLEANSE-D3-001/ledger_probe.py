# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Production ledger facades, snapshot isolation and confirmed physical-source release."""

from agentos.identity import ServicePrincipal
from contracts.knowledge.scope import StorageObjectReference
from management.services.file.object_deletion import StorageObjectDeletion
from nexent.storage.models import Comparison, PageRequest, RecordQuery
from nexent.storage.errors import Conflict, NotFound
from nexent.storage.models import FieldPatch, ObjectRef, Revision, StorageScope

from infrastructure.rdb.storage_ledger import HISTORY, LEDGER, bind_ledger_records
from infrastructure.storage.files.ledger import ledger_record_ports


def check_ledger_access(engine, objects, source, size, context):
    tenant, bucket, key = "tenant-a", source["bucket_name"], source["object_name"]
    total = size * 3
    deletion = StorageObjectDeletion()
    reference = StorageObjectReference(bucket, key)
    committed = RecordQuery(where=Comparison("status", "eq", "COMMITTED"))
    with ledger_record_ports(tenant, "snapshot", context=context()) as records:
        actual_total = records.sum(LEDGER, "raw_bytes", committed, context=context())
        grouped = records.sum_by(LEDGER, "raw_bytes", "knowledge_id", committed, context=context())
        assert type(actual_total) is int and actual_total == total
        assert grouped == {1: total}
        assert all(type(k) is int and type(v) is int for k, v in grouped.items())
        page = records.query(LEDGER, committed, PageRequest(), context=context())
        assert not page.next_cursor and len(page.items) == 3
        assert all(row["knowledge_id"] == 1 for row in page.items)
        assert {row["object_name"]: row["raw_bytes"] for row in page.items
                if row["bucket_name"] == bucket and row["object_name"] in (key, "missing")} == {key: size}
        assert deletion._row(records, reference, context())["tenant_id"] == tenant
    with ledger_record_ports("tenant-b", "snapshot", context=context()) as other:
        assert deletion._row(other, reference, context()) is None
    writer = bind_ledger_records(
        StorageScope("management", tenant, "concurrent", {LEDGER, HISTORY}), engine
    )
    try:
        with ledger_record_ports(tenant, "snapshot", context=context()) as snapshot:
            try:
                with snapshot.transaction(context=context()) as tx:
                    before = tx.get(
                        LEDGER, source["storage_object_id"], context=context()
                    )
                    writer.patch(
                        LEDGER,
                        before["storage_object_id"],
                        FieldPatch(set_values={"status": "COMMITTED"}),
                        expected=Revision(str(before["version"])),
                        context=context(),
                    )
                    assert (
                        tx.get(LEDGER, before["storage_object_id"], context=context())[
                            "version"
                        ]
                        == before["version"]
                    )
                    tx.patch(
                        LEDGER,
                        before["storage_object_id"],
                        FieldPatch(set_values={"status": "COMMITTED"}),
                        expected=Revision(str(before["version"])),
                        context=context(),
                    )
            except Conflict:
                pass
            else:
                raise AssertionError(
                    "repeatable-read concurrent update did not produce a known conflict"
                )
    finally:
        writer.close()
    # This fixture's sole writer has returned and its managed work has drained.
    # Do not claim atomic ETag deletion: the generic adapter intentionally refuses it.
    assert objects.delete(ObjectRef("files", key), context=context()).deleted
    try:
        objects.stat(ObjectRef("files", key), context=context())
    except NotFound:
        pass
    else:
        raise AssertionError("source is still present before charge release")
    actor = ServicePrincipal("source-cleanup", tenant)
    assert deletion._release(reference, actor, context())
    assert deletion._release(reference, actor, context())
    with ledger_record_ports(tenant, "snapshot", context=context()) as records:
        assert deletion._row(records, reference, context()) is None
        history = deletion._row(records, reference, context(), history=True)
        assert history["delete_flag"] == "Y" and history["status"] == "DELETED"
        assert history["updated_by"] == actor.user_id
        assert records.sum(LEDGER, "raw_bytes", committed, context=context()) == size * 2
