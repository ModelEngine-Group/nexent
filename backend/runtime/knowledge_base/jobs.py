# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime KB admission, writer fencing and authoritative visibility over RecordStore."""

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

from contracts.agentos_knowledge import (
    KnowledgeFileDelete,
    KnowledgeFileUpload,
    KnowledgeJobInspection,
    KnowledgeJobLookup,
    KnowledgeJobState,
    knowledge_job_id,
)
from contracts.knowledge_chunk_mutation import ACTIVE_STATUSES, CHANGES
from contracts.knowledge_deletion import runtime_file_delete_request
from nexent.storage.errors import (
    Conflict,
    InvalidInput,
    NotFound,
    OutcomeUnknown,
    ScopeDenied,
)
from nexent.storage.models import (
    Comparison,
    FieldPatch,
    Junction,
    PageRequest,
    RecordQuery,
    Revision,
    WriteOutcome,
)
from runtime.knowledge_base.chunk_journal import (
    ChunkMutationJournal,
    assert_knowledge_open,
)

JOBS = "runtime_knowledge_jobs"
FILES = "runtime_knowledge_files"


class KnowledgeJobNotFound(NotFound):
    """The scoped Runtime store has no row for the requested job ID."""


def _all(*terms):
    return Junction("and", terms)


def job_state(row):
    return KnowledgeJobState(
        writer_ended=row.get('writer_ended'),
        reconcile_required=row.get('reconcile_required'),
        processed_chunks=row.get("processed_chunks"),
        total_chunks=row.get("total_chunks"),
        **{
            name: row[name]
            for name in (
                "knowledge_id",
                "file_id",
                "file_version",
                "job_id",
                "status",
                "error_code",
                "physical_cleanup_complete",
            )
        }
    )


def _lookup(row):
    return KnowledgeJobLookup(
        **{
            name: row[name]
            for name in ("knowledge_id", "file_id", "file_version", "job_id")
        }
    )


def _file_id(tenant_id, reference):
    return uuid5(
        NAMESPACE_URL,
        json.dumps(
            [
                "runtime-kb-file",
                tenant_id,
                reference.knowledge_id,
                reference.file_id,
            ],
            separators=(",", ":"),
        ),
    ).hex


def _file_record(tx, reference, context, *, create=False):
    key = _file_id(tx.scope.tenant_id, reference)
    row = tx.get(FILES, key, context=context)
    if row is None and create:
        row = tx.create(
            FILES,
            {
                "record_id": key,
                "knowledge_id": reference.knowledge_id,
                "file_id": reference.file_id,
                "latest_version": -1,
                "active_job_id": None,
                "visible_job_id": None,
                "visible_version": None,
                "visible_generation": None,
                "tombstone_version": -1,
            },
            context=context,
        )
    return row


def lock_file_manifest(tx, reference, context, *, create=False):
    ChunkMutationJournal(tx, reference.knowledge_id)._locked_state(tx, context)
    row = _file_record(tx, reference, context, create=create)
    if row is None:
        raise NotFound()
    # A CAS update holds the file row lock until the surrounding transaction ends.
    return KnowledgeJobs._patch(tx, FILES, row, {}, context)


class KnowledgeJobs:
    def __init__(self, records, *, authorize, clock=None):
        scope = records.scope
        if (
            scope.system
            or scope.service_role != "runtime"
            or not {JOBS, FILES} <= scope.namespaces
        ):
            raise ScopeDenied()
        if not callable(authorize):
            raise InvalidInput()
        self.records, self.authorize = records, authorize
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _job(self, tx, lookup, context, *, missing=NotFound):
        row = tx.get(JOBS, lookup.job_id, context=context)
        if row is None:
            raise missing()
        if (
            row["user_id"] != self.records.scope.actor_id
            or any(
                row[name] != getattr(lookup, name)
                for name in ("knowledge_id", "file_id", "file_version")
            )
        ):
            raise NotFound()
        return row

    @staticmethod
    def _patch(tx, dataset, row, values, context):
        key = row["job_id" if dataset == JOBS else "record_id"]
        receipt = tx.patch(
            dataset,
            key,
            FieldPatch(set_values=values),
            expected=Revision(str(row["revision"])),
            context=context,
        )
        if receipt.outcome is WriteOutcome.UNKNOWN:
            raise OutcomeUnknown(operation_id=context.operation_id)
        if receipt.outcome is not WriteOutcome.CONFIRMED or not receipt.matched:
            raise Conflict()
        return tx.get(dataset, key, context=context)

    @staticmethod
    def _covered(reference):
        return _all(
            Comparison("knowledge_id", "eq", reference.knowledge_id),
            Comparison("file_id", "eq", reference.file_id),
            Comparison("file_version", "lte", reference.file_version),
        )

    def _cancel_covered(self, tx, reference, context):
        cursor = None
        while True:
            page = tx.query(
                JOBS,
                RecordQuery(where=self._covered(reference)),
                PageRequest(limit=100, cursor=cursor),
                context=context,
            )
            for row in page.items:
                if row["operation"] == "upload" and row["status"] in {
                    "queued",
                    "running",
                }:
                    self._patch(tx, JOBS, row, {"status": "cancelled"}, context)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor

    def submit(self, request, *, context):
        if (
            not isinstance(request, (KnowledgeFileUpload, KnowledgeFileDelete))
            or max(request.knowledge_id, request.file_version) > 2**31 - 1
        ):
            raise InvalidInput()
        self.authorize(request, context=context)
        operation = "upload" if isinstance(request, KnowledgeFileUpload) else "delete"
        payload = request.model_dump(mode="json")
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
        if len(encoded) > 16384:
            raise InvalidInput()
        digest = hashlib.sha256(encoded).hexdigest()
        job_id = knowledge_job_id(request, self.records.scope.tenant_id, self.records.scope.actor_id)
        lookup = KnowledgeJobLookup(
            knowledge_id=request.knowledge_id,
            file_id=request.file_id,
            file_version=request.file_version,
            job_id=job_id,
        )
        if self.records.get(JOBS, job_id, context=context) is not None:
            existing = self._job(self.records, lookup, context)
            if existing["request_hash"] != digest:
                raise Conflict()
            return job_state(existing)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, request, context, create=True)
            # Another request may have admitted this exact job after the first read.
            if tx.get(JOBS, job_id, context=context) is not None:
                existing = self._job(tx, lookup, context)
                if existing["request_hash"] != digest:
                    raise Conflict()
                return job_state(existing)
            if operation == "upload":
                assert_knowledge_open(tx, request.knowledge_id, context=context)
                if (
                    request.file_version <= manifest["tombstone_version"]
                    or request.file_version < manifest["latest_version"]
                ):
                    raise Conflict()
                active = (
                    tx.get(JOBS, manifest["active_job_id"], context=context)
                    if manifest["active_job_id"]
                    else None
                )
                if (
                    active
                    and active["file_version"] == request.file_version
                    and (not active["writer_ended"] or active['reconcile_required'])
                ):
                    raise Conflict()
                self._cancel_covered(tx, request, context)
                values = {
                    "latest_version": request.file_version,
                    "active_job_id": job_id,
                }
            else:
                self._cancel_covered(tx, request, context)
                values = {
                    "tombstone_version": max(
                        manifest["tombstone_version"], request.file_version
                    )
                }
                if manifest["latest_version"] <= request.file_version:
                    values["active_job_id"] = None
                if (
                    manifest["visible_version"] is not None
                    and manifest["visible_version"] <= request.file_version
                ):
                    values.update(
                        visible_job_id=None,
                        visible_version=None,
                        visible_generation=None,
                    )
            row = tx.create(
                JOBS,
                {
                    "job_id": job_id,
                    "user_id": self.records.scope.actor_id,
                    "knowledge_id": request.knowledge_id,
                    "file_id": request.file_id,
                    "file_version": request.file_version,
                    "operation": operation,
                    "request_hash": digest,
                    "request_payload": payload,
                    "status": "queued" if operation == "upload" else "cleanup_pending",
                    "owner_id": None,
                    "attempt_id": None,
                    "lease_until": None,
                    "write_started": False,
                    "writer_ended": True,
                    "reconcile_required": False,
                    "chunk_count": None,
                    "error_code": None,
                    "physical_cleanup_complete": False,
                },
                context=context,
            )
            self._patch(tx, FILES, manifest, values, context)
        return job_state(row)

    def inspect(self, lookup, *, context):
        self.authorize(lookup, context=context)
        scope = self.records.scope
        delete_id = knowledge_job_id(runtime_file_delete_request(lookup), scope.tenant_id, scope.actor_id)
        missing = KnowledgeJobNotFound if lookup.job_id == delete_id else NotFound
        row = self._job(self.records, lookup, context, missing=missing)
        state = job_state(row)
        if isinstance(lookup, KnowledgeJobInspection) and lookup.confirm_publication:
            if row["operation"] != "upload":
                raise InvalidInput()
            manifest = _file_record(self.records, lookup, context)
            state.publication_confirmed = bool(
                state.status == "completed" and state.writer_ended is True and state.reconcile_required is False
                and row["attempt_id"] and manifest
                and manifest["visible_job_id"] == lookup.job_id
                and manifest["visible_version"] == lookup.file_version
                and manifest["visible_generation"] == row["attempt_id"]
                and lookup.file_version > manifest["tombstone_version"]
            )
        return state

    @staticmethod
    def _current(manifest, job):
        return (
            manifest["active_job_id"] == job["job_id"]
            and job["file_version"] > manifest["tombstone_version"]
        )

    def claim(self, lookup, *, owner_id, lease_seconds, context):
        if (
            not isinstance(owner_id, str)
            or not 0 < len(owner_id) <= 100
            or type(lease_seconds) is not int
            or not 0 < lease_seconds <= 3600
        ):
            raise InvalidInput()
        self.authorize(lookup, context=context)
        # Check ownership before touching a file visible to other users of the tenant.
        self._job(self.records, lookup, context)
        now = self.clock()
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, lookup, context)
            row = self._job(tx, lookup, context)
            eligible = row["status"] == "queued" or (
                row["status"] == "running"
                and datetime.fromisoformat(row["lease_until"]) <= now
            )
            if (
                row["operation"] != "upload"
                or not eligible
                or row["write_started"]
                or row["reconcile_required"]
                or not self._current(manifest, row)
            ):
                return None
            return self._patch(
                tx,
                JOBS,
                row,
                {
                    "status": "running",
                    "owner_id": owner_id,
                    "attempt_id": uuid4().hex,
                    "lease_until": (now + timedelta(seconds=lease_seconds)).isoformat(),
                },
                context,
            )

    def _attempt(self, tx, handle, context, *, allow_cancelled=False, lease=True):
        row = self._job(tx, _lookup(handle), context)
        if row["status"] not in (
            {"running", "cancelled", "failed"} if allow_cancelled else {"running"}
        ) or any(
            not row[name] or row[name] != handle[name]
            for name in ("owner_id", "attempt_id")
        ):
            return None
        if lease and datetime.fromisoformat(row["lease_until"]) <= self.clock():
            return None
        return row

    def begin_execution(self, handle, *, context):
        self.authorize(_lookup(handle), context=context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, _lookup(handle), context)
            row = self._attempt(tx, handle, context)
            assert_knowledge_open(tx, handle["knowledge_id"], context=context)
            chunk_writes = tx.count(CHANGES, RecordQuery(where=_all(
                Comparison("knowledge_id", "eq", handle["knowledge_id"]),
                Comparison("file_id", "eq", handle["file_id"]),
                Comparison("file_version", "eq", handle["file_version"]),
                Comparison("status", "in", list(ACTIVE_STATUSES)),
            )), context=context)
            if row is None or row["write_started"] or not self._current(manifest, row) or chunk_writes:
                return False
            self._patch(
                tx,
                JOBS,
                row,
                {
                    "write_started": True,
                    "writer_ended": False,
                    "reconcile_required": True,
                },
                context,
            )
            if manifest["visible_version"] == row["file_version"]:
                self._patch(
                    tx,
                    FILES,
                    manifest,
                    {
                        "visible_job_id": None,
                        "visible_version": None,
                        "visible_generation": None,
                    },
                    context,
                )
        return True

    def renew(self, handle, *, lease_seconds, context):
        if type(lease_seconds) is not int or not 0 < lease_seconds <= 3600:
            raise InvalidInput()
        self.authorize(_lookup(handle), context=context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, _lookup(handle), context)
            row = self._attempt(tx, handle, context)
            if row is None or not self._current(manifest, row):
                return False
            self._patch(
                tx,
                JOBS,
                row,
                {
                    "lease_until": (
                        self.clock() + timedelta(seconds=lease_seconds)
                    ).isoformat()
                },
                context,
            )
        return True

    def progress(self, handle, *, processed_chunks, total_chunks, context):
        if (any(type(value) is not int or not 0 <= value <= 2**31 - 1 for value in (processed_chunks, total_chunks))
                or processed_chunks > total_chunks):
            raise InvalidInput()
        self.authorize(_lookup(handle), context=context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, _lookup(handle), context)
            row = self._attempt(tx, handle, context)
            if row is None or not row["write_started"] or not self._current(manifest, row):
                return False
            if (row["total_chunks"] is not None and row["total_chunks"] != total_chunks
                    or row["processed_chunks"] is not None and row["processed_chunks"] > processed_chunks):
                raise Conflict()
            if row["processed_chunks"] != processed_chunks or row["total_chunks"] != total_chunks:
                self._patch(tx, JOBS, row, {"processed_chunks": processed_chunks, "total_chunks": total_chunks}, context)
        return True

    def complete(self, handle, *, chunk_count, context):
        if type(chunk_count) is not int or not 0 <= chunk_count <= 2**31 - 1:
            raise InvalidInput()
        self.authorize(_lookup(handle), context=context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, _lookup(handle), context)
            row = self._attempt(tx, handle, context)
            if (
                row is None
                or not row["write_started"]
                or not self._current(manifest, row)
            ):
                return False
            if row["total_chunks"] is not None and (row["total_chunks"] != chunk_count or row["processed_chunks"] != chunk_count):
                raise Conflict()
            self._patch(
                tx,
                JOBS,
                row,
                {
                    "status": "completed",
                    "writer_ended": True,
                    "reconcile_required": False,
                    "chunk_count": chunk_count,
                    "processed_chunks": chunk_count,
                    "total_chunks": chunk_count,
                },
                context,
            )
            self._patch(
                tx,
                FILES,
                manifest,
                {
                    "visible_job_id": row["job_id"],
                    "visible_version": row["file_version"],
                    "visible_generation": row["attempt_id"],
                },
                context,
            )
        return True

    def end_attempt(self, handle, *, writer_ended, context):
        if type(writer_ended) is not bool:
            raise InvalidInput()
        # A cancelled or revoked owner may still record its own definitive resource closure.
        with self.records.transaction(context=context) as tx:
            lock_file_manifest(tx, _lookup(handle), context)
            row = self._attempt(tx, handle, context, allow_cancelled=True, lease=False)
            if row is None:
                return False
            writer_ended = row["writer_ended"] or writer_ended
            self._patch(
                tx,
                JOBS,
                row,
                {
                    "status": "cancelled" if row["status"] == "cancelled" else "failed",
                    "writer_ended": writer_ended,
                    "reconcile_required": not writer_ended,
                    "error_code": "KNOWLEDGE_EXECUTION_FAILED"
                    if writer_ended
                    else "KNOWLEDGE_OUTCOME_UNKNOWN",
                },
                context,
            )
        return True

    def _writers_active(self, tx, reference, context):
        if tx.count(CHANGES, RecordQuery(where=_all(
            self._covered(reference), Comparison("status", "in", list(ACTIVE_STATUSES)),
        )), context=context):
            return True
        return bool(
            tx.count(
                JOBS,
                RecordQuery(
                    where=_all(
                        self._covered(reference),
                        Comparison("operation", "eq", "upload"),
                        Comparison("write_started", "eq", True),
                        Comparison("writer_ended", "eq", False),
                    )
                ),
                context=context,
            )
        )

    def cleanup_ready(self, lookup, *, context):
        self.authorize(lookup, context=context)
        row = self._job(self.records, lookup, context)
        if row["operation"] != "delete":
            raise InvalidInput()
        with self.records.transaction(context=context) as tx:
            lock_file_manifest(tx, lookup, context)
            return not self._writers_active(tx, lookup, context)

    def begin_delete(self, lookup, *, owner_id, context):
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 100:
            raise InvalidInput()
        self.authorize(lookup, context=context)
        self._job(self.records, lookup, context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, lookup, context)
            row = self._job(tx, lookup, context)
            if row["operation"] != "delete":
                raise InvalidInput()
            if manifest["tombstone_version"] < lookup.file_version:
                raise Conflict()
            if (row["status"] != "cleanup_pending" or row["owner_id"] is not None
                    or row["write_started"] or row["reconcile_required"]
                    or self._writers_active(tx, lookup, context)):
                return None
            return self._patch(tx, JOBS, row, {
                "owner_id": owner_id, "attempt_id": uuid4().hex,
                "write_started": True, "writer_ended": False, "reconcile_required": True,
            }, context)

    def finish_delete(self, handle, *, physical_absence_confirmed, deleted_count, context):
        if (physical_absence_confirmed is not True or type(deleted_count) is not int
                or not 0 <= deleted_count <= 2**31 - 1):
            raise InvalidInput()
        if not isinstance(handle, dict):
            raise Conflict()
        lookup = _lookup(handle)
        self.authorize(lookup, context=context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, lookup, context)
            row = self._job(tx, lookup, context)
            if row["operation"] != "delete":
                raise InvalidInput()
            if (manifest["tombstone_version"] < lookup.file_version
                or row["status"] not in {"cleanup_pending", "deleted"}
                or not row["write_started"] or any(
                not row[name] or row[name] != handle.get(name)
                for name in ("owner_id", "attempt_id")
            )):
                raise Conflict()
            if self._writers_active(tx, lookup, context):
                raise Conflict()
            if row['status'] == 'deleted' and (row['processed_chunks'], row['total_chunks']) != (deleted_count, deleted_count):
                raise Conflict()
            if row["status"] != "deleted":
                row = self._patch(
                    tx,
                    JOBS,
                    row,
                    {"status": "deleted", "physical_cleanup_complete": True,
                     "writer_ended": True, "reconcile_required": False,
                     'processed_chunks': deleted_count, 'total_chunks': deleted_count},
                    context,
                )
        return job_state(row)

    def native_cleanup_generations(self, handle, *, context):
        """Resolve exact native upload attempts covered by the owned file tombstone."""
        lookup = _lookup(handle)
        self.authorize(lookup, context=context)
        with self.records.transaction(context=context) as tx:
            manifest = lock_file_manifest(tx, lookup, context)
            row = self._job(tx, lookup, context)
            if (row["operation"] != "delete" or row["status"] != "cleanup_pending"
                or not row["write_started"] or not row["reconcile_required"]
                or manifest["tombstone_version"] < lookup.file_version
                or any(not row[name] or row[name] != handle.get(name) for name in ("owner_id", "attempt_id"))
                or self._writers_active(tx, lookup, context)):
                raise Conflict()
            where = _all(self._covered(lookup), Comparison("operation", "eq", "upload"),
                         Comparison("write_started", "eq", True))
            query = RecordQuery(where=where, fields=("attempt_id", "file_version", "request_payload"))
            cursor, generations = None, {}
            while True:
                page = tx.query(JOBS, query, PageRequest(limit=500, cursor=cursor), context=context)
                for upload in page.items:
                    if upload["request_payload"].get("native_documents") is not True:
                        continue
                    generation = upload["attempt_id"]
                    if not isinstance(generation, str) or not re.fullmatch(r"[0-9a-f]{32}", generation) or generation in generations:
                        raise Conflict()
                    generations[generation] = upload["file_version"]
                cursor = page.next_cursor
                if cursor is None:
                    return generations

    def is_visible(self, reference, generation, *, context):
        # Search authorizes its knowledge scope before applying this authoritative final filter.
        row = _file_record(self.records, reference, context)
        return bool(
            row
            and row["visible_version"] == reference.file_version
            and row["visible_generation"] == generation
            and reference.file_version > row["tombstone_version"]
        )
