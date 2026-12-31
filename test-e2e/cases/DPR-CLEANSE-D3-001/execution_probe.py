# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Actual broker, KB admission and tenant output objects with a controlled parser."""

import hashlib
from datetime import datetime, timedelta, timezone
from threading import Event

from agentos.knowledge.protocol import CleanseArtifact, ObjectReference
from contracts.knowledge.cleanse import KnowledgeCleanseLookup, KnowledgeCleanseRequest, cleanse_lookup
from management.services.file.cleanse.execution import consume_cleanse_once
from management.services.file.cleanse.executor import CleanseExecutor
from management.services.file.cleanse.jobs import DATASET
from management.services.file.cleanse.root import dispatch_ready, serve
from management.services.file.cleanse.worker import HANDLER
from management.services.file.knowledge.cleanse_service import KnowledgeCleanseService
from nexent.storage.errors import NotFound
from nexent.storage.models import (
    Comparison,
    FieldPatch,
    ObjectRef,
    PageRequest,
    RecordQuery,
    Revision,
    StorageScope,
    TaskEnvelope,
)

from infrastructure.object_storage.cleanse_objects import bind_cleanse_objects
from infrastructure.storage.knowledge.cleanse import knowledge_cleanse_ports
from infrastructure.object_storage.composition import (
    _configured_client,
    _configured_environment,
)
from infrastructure.object_storage.port import ObjectBinding, S3ObjectStore


class Parser:
    def ensure_initialized(self):
        pass

    def file_structure(self, *, file_data, filename):
        return [{"content": file_data.decode("utf-8"), "metadata": {"page": 1}}], []


def check_execution(queue, row, context):
    with knowledge_cleanse_ports("tenant-a", "user-a", context=context()) as (
        _,
        resources,
    ):
        file = resources.get("cleanse_files", row["file_id"], context=context())
    request = KnowledgeCleanseRequest(
        knowledge_id=row["knowledge_id"],
        file_id=row["file_id"],
        file_version=row["source_generation"],
        filename=file["original_filename"],
        source=ObjectReference(
            space=row["source_space"],
            key=row["source_key"],
            version=row["source_revision"],
            sha256=row["source_sha256"],
        ),
        idempotency_key="production-worker",
    )
    api = KnowledgeCleanseService(parser_version="parser-v1")
    state = api.submit(
        request, tenant_id="tenant-a", user_id="user-a", context=context()
    )
    task = TaskEnvelope(state.job_id, HANDLER, {"job_id": state.job_id})
    queue.enqueue(task, context=context())
    calls = []

    def execute(snapshot, request, *, tick, context, on_finished):
        tick(context=context)
        objects = bind_cleanse_objects(
            "tenant-a", "user-a", request.source, context=context, run=cleanse_lookup(snapshot, request)
        )
        executor = CleanseExecutor(
            runtime=Parser(), objects=objects, parser_version="parser-v1"
        )
        try:
            result = executor(snapshot, request, context=context)
            tick(context=context)
            calls.append(result)
            return result
        finally:
            executor.close()
            on_finished()

    assert consume_cleanse_once(
        queue,
        owner_id="worker-proof",
        parser_version="parser-v1",
        execute=execute,
        lease_seconds=60,
        context=context(),
    )
    lookup = KnowledgeCleanseLookup(
        knowledge_id=request.knowledge_id,
        file_id=request.file_id,
        file_version=request.file_version,
        job_id=state.job_id,
    )
    completed = api.inspect(
        lookup, tenant_id="tenant-a", user_id="user-a", context=context()
    )
    assert completed.status == "completed" and completed.artifact == calls[0]
    assert completed.artifact.key == (
        f"knowledge-cleanse/{lookup.knowledge_id}/{lookup.file_id}/{lookup.file_version}/"
        f"{lookup.job_id}/artifacts/{request.source.sha256}/{completed.artifact.sha256}.json"
    )
    queue.enqueue(task, context=context())
    assert consume_cleanse_once(
        queue,
        owner_id="worker-proof",
        parser_version="parser-v1",
        execute=execute,
        lease_seconds=60,
        context=context(),
    )
    assert len(calls) == 1
    root_state = api.submit(
        request.model_copy(update={"idempotency_key": "root-stop"}),
        tenant_id="tenant-a",
        user_id="user-a",
        context=context(),
    )
    stop = Event()

    def stop_after_execute(*args, **kwargs):
        result = execute(*args, **kwargs)
        stop.set()
        return result

    serve(
        stop,
        owner_id="root-proof",
        parser_version="parser-v1",
        execute=stop_after_execute,
    )
    root_lookup = lookup.model_copy(update={"job_id": root_state.job_id})
    assert (
        api.inspect(
            root_lookup, tenant_id="tenant-a", user_id="user-a", context=context()
        ).status
        == "completed"
    )
    with knowledge_cleanse_ports("tenant-a", "proof", context=context()) as (jobs, _):
        finished = jobs.query(
            DATASET,
            RecordQuery(where=Comparison("job_id", "eq", root_state.job_id)),
            PageRequest(limit=1),
            context=context(),
        ).items[0]
        assert finished["reconcile_required"] is False
    crashed = api.submit(
        request.model_copy(update={"idempotency_key": "root-crash"}),
        tenant_id="tenant-a",
        user_id="user-a",
        context=context(),
    )

    def crash(*args, **kwargs):
        with knowledge_cleanse_ports("tenant-a", "proof", context=context()) as (
            jobs,
            _,
        ):
            admitted = jobs.query(
                DATASET,
                RecordQuery(where=Comparison("job_id", "eq", crashed.job_id)),
                PageRequest(limit=1),
                context=context(),
            ).items[0]
            assert admitted["reconcile_required"] is True
        raise SystemExit("controlled root loss")

    try:
        dispatch_ready(
            owner_id="crash-proof",
            parser_version="parser-v1",
            stop=Event(),
            execute=crash,
        )
    except SystemExit:
        pass
    else:
        raise AssertionError("controlled crash did not reach dispatch")
    with knowledge_cleanse_ports("tenant-a", "proof", context=context()) as (jobs, _):
        pending = jobs.query(
            DATASET,
            RecordQuery(where=Comparison("job_id", "eq", crashed.job_id)),
            PageRequest(limit=1),
            context=context(),
        ).items[0]
        assert pending["reconcile_required"] is True
        jobs.patch(
            DATASET,
            pending["id"],
            FieldPatch(
                set_values={
                    "lease_until": (
                        datetime.now(timezone.utc) - timedelta(seconds=1)
                    ).isoformat()
                }
            ),
            expected=Revision(str(pending["revision"])),
            context=context(),
        )
    assert dispatch_ready(
        owner_id="replacement-proof",
        parser_version="parser-v1",
        stop=Event(),
        execute=crash,
    ) == {"enqueued": 0, "consumed": 0}
    environment = _configured_environment()
    for tenant in ("tenant-a", "tenant-b"):
        objects = S3ObjectStore(
            StorageScope("management", tenant, "proof", {"files"}),
            ObjectBinding(
                "files", environment.MINIO_DEFAULT_BUCKET, "", {"management"}
            ),
            _configured_client,
        )
        ref = ObjectRef(
            "files", completed.artifact.key, Revision(completed.artifact.version)
        )
        try:
            if tenant == "tenant-a":
                with objects.open_read(ref, context=context()) as stream:
                    data = stream.read()
                assert hashlib.sha256(data).hexdigest() == completed.artifact.sha256
                artifact = CleanseArtifact.model_validate_json(data)
                assert artifact.source == request.source and artifact.blocks[0].content
                assert artifact.blocks[0].location == {"page": 1, "filename": request.filename}
            else:
                try:
                    objects.stat(ObjectRef(ref.space, ref.key), context=context())
                except NotFound:
                    pass
                else:
                    raise AssertionError("output object escaped its tenant partition")
        finally:
            objects.close()
    return completed.artifact
