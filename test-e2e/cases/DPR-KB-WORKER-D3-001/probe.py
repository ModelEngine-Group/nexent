# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute Runtime uploads over real storage and live signed Management grants."""

import asyncio
import hashlib
import io
import json
import socket
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

root = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(root), str(root / "backend"), str(root / "sdk")]
sys.path.insert(0, str(root / "test-e2e/infra/automation"))

from shared.merged_migrations import merged_migration_sql

import httpx
import uvicorn
from content_probe import prepare_content, prove_content
from agentos.knowledge.protocol import (
    KNOWLEDGE_UPLOAD_DISPATCH_UNAVAILABLE,
    KnowledgeFileReference,
    KnowledgeFileUpload,
    KnowledgeJobLookup,
    ObjectReference,
    knowledge_job_id,
)
from contracts.constants import environment
from agentos.errors import RuntimeUpstreamError
from contracts.knowledge.cleanse import KnowledgeCleanseRequest
from contracts.knowledge.deletion import KnowledgeDeletionIntent
from deletion_probe import prove_deletion
from fastapi import FastAPI
from management.api.knowledge_base.agentos_authorization import (
    create_knowledge_authorization_router,
)
from management.services.file.cleanse.projection import cleanse_object
from management.services.file.cleanse.authorization import KnowledgeCleanseAuthorization
from management.services.file.cleanse.jobs import CleanseJobs
from management.services.knowledge_base.tool_files import resolve_tool_files
from nexent.core.concurrency import (
    LanePolicy,
    ManagedTaskSpec,
    ThreadManager,
    clear_default_thread_manager,
    set_default_thread_manager,
)
from nexent.core.gateway.model_context import EmbeddingContext
from nexent.core.gateway.modality.embedding.openai import OpenAICompatibleEmbeddingAdapter
from nexent.storage.models import (
    Comparison,
    ObjectRef,
    OperationContext,
    Revision,
    StorageScope,
    VectorKey,
)
from runtime.agentos.prepared import knowledge as prepared_knowledge
from runtime.agentos.routers.knowledge import create_knowledge_router
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.agentos.routers.model import create_model_router
from runtime.agentos.routers.tools import create_tool_router
from runtime.knowledge_base.files.deletion import KnowledgeDeleteWorker
from runtime.knowledge_base.ingestion.dispatch import knowledge_lifespan
from runtime.knowledge_base.jobs import KnowledgeJobs
from runtime.knowledge_base.tools.sdk import RuntimeKnowledgeTool
from runtime.knowledge_base.search import KnowledgeSearchService
from runtime.knowledge_base.admission import KnowledgeService
from runtime.knowledge_base.tools.retrieval import KnowledgeToolSearch
from runtime.knowledge_base.ingestion.worker import KnowledgeUploadWorker
from runtime.model.inference import ModelService
from search_probe import prove_deleted_search, prove_search
from stores import Stores

from web.server.health import install_health_contract
from web.agentos_client import AgentOSClient
from agentos.identity import ServicePrincipal
from infrastructure.object_storage.cleanse_objects import bind_cleanse_objects
from infrastructure.vdb.knowledge_layout import bind_knowledge_vectors
from infrastructure.object_storage.composition import bind_source_objects
from infrastructure.rdb.account_record import (
    TenantGroupInfo,
    TenantGroupUser,
    UserAccount,
    UserTenant,
)
from infrastructure.rdb.cleanse_jobs import DATASET, bind_cleanse_jobs, cleanse_jobs
from infrastructure.rdb.cleanse_resources import TABLES, bind_cleanse_resources
from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle
from infrastructure.rdb.knowledge_jobs import FILES, JOBS, bind_knowledge_jobs
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
from infrastructure.rdb.model_metadata import read_model_metadata
from infrastructure.rdb.model_record import ModelRecord


def context():
    return OperationContext("worker-probe", time.monotonic() + 30)


def lookup(state):
    return KnowledgeJobLookup(
        **state.model_dump(
            include={"knowledge_id", "file_id", "file_version", "job_id"}
        )
    )


def main(run_id, *, dispatch_only=False):
    assert len(run_id) == 32 and all(char in "0123456789abcdef" for char in run_id)
    stores = Stores(run_id)
    owned, listener = [], None
    evidence = {}
    try:
        for key, value in stores.start().items():
            setattr(environment, key, value)
        engine = stores.engine
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE SCHEMA nexent")
            for table in (
                UserTenant.__table__,
                TenantGroupInfo.__table__,
                TenantGroupUser.__table__,
                UserAccount.__table__,
                KnowledgeRecord.__table__,
                KnowledgeFileLifecycle.__table__,
                cleanse_jobs,
                ModelRecord.__table__,
            ):
                table.create(connection)
            migrations = root / "deploy/sql/migrations"
            for name in (
                "v2.9.0_017_runtime_knowledge_jobs.sql",
                "v2.9.0_022_knowledge_progress_snapshot.sql",
                "v2.9.0_027_runtime_knowledge_base_deletion.sql",
                "v2.9.0_030_runtime_chunk_mutations.sql",
                "v2.9.0_031_runtime_collection_setup.sql",
                "v2.9.0_034_runtime_native_chunk_mutations.sql",
            ):
                connection.exec_driver_sql(merged_migration_sql((migrations / name).name))
            connection.execute(
                UserTenant.__table__.insert().values(
                    user_tenant_id=1,
                    user_id="user-a",
                    tenant_id="tenant-a",
                    delete_flag="N",
                )
            )
            connection.execute(
                UserAccount.__table__.insert().values(
                    account_id=1, user_id="user-a", user_roles=["DEV"], delete_flag="N"
                )
            )
            connection.execute(
                KnowledgeRecord.__table__.insert().values(
                    knowledge_id=1,
                    index_name="kb-worker",
                    embedding_model_id=2,
                    knowledge_sources="elasticsearch",
                    tenant_id="tenant-a",
                    created_by="user-a",
                    delete_flag="N",
                )
            )
        with engine.begin() as connection:
            for model_id, tenant, kind, deleted in ((2, "tenant-a", "embedding", "N"), (3, "tenant-a", "rerank", "N"),
                                                      (4, "tenant-b", "embedding", "N"), (5, "tenant-a", "embedding", "Y")):
                connection.execute(ModelRecord.__table__.insert().values(model_id=model_id, tenant_id=tenant,
                    model_name=f"model-{model_id}", model_type=kind, display_name=f"Model {model_id}", delete_flag=deleted,
                    api_key="catalog-must-not-return-this-secret"))
        content = b"Runtime owned worker integration"
        objects = bind_source_objects("tenant-a", "user-a", "source", "worker-files")
        owned.append(objects)
        metadata = objects.put(
            ObjectRef("files", "source"),
            io.BytesIO(content),
            content_type="text/plain",
            size=len(content),
            context=context(),
        )
        source = ObjectReference(
            space="files",
            key="source",
            version=metadata.ref.version.value,
            sha256=metadata.sha256,
        )
        outputs = bind_cleanse_objects("tenant-a", "user-a", source, context=context())
        owned.append(outputs)
        parser = SimpleNamespace(
            file_structure=lambda **kwargs: ([{"content": content.decode()}], [])
        )
        artifact = cleanse_object(
            source,
            "source.txt",
            "v2",
            parser=parser,
            objects=outputs,
            context=context(),
        )
        upload_files = tuple(char * 32 for char in ("abde" if dispatch_only else "ab"))
        with engine.begin() as connection:
            for file_id in upload_files:
                connection.execute(
                    KnowledgeFileLifecycle.__table__.insert().values(
                        file_id=file_id,
                        knowledge_id=1,
                        tenant_id="tenant-a",
                        index_name="kb-worker",
                        original_filename="source.txt",
                        status="UPLOADED",
                        delete_flag="N",
                        source_generation=0,
                        source_space=source.space,
                        source_key=source.key,
                        source_revision=source.version,
                        source_sha256=source.sha256,
                    )
                )
        resources = bind_cleanse_resources(
            StorageScope("management", "tenant-a", "user-a", set(TABLES)), engine
        )
        clean_records = bind_cleanse_jobs(
            StorageScope("management", "tenant-a", "user-a", {DATASET}), engine
        )
        records = bind_knowledge_jobs(
            StorageScope("runtime", "tenant-a", "user-a", {FILES, JOBS}), engine
        )
        owned.extend((resources, clean_records, records))
        clean_policy = CleanseJobs(
            clean_records,
            authorize=KnowledgeCleanseAuthorization(
                resources, user_id="user-a"
            ).authorize,
            parser_version="v2",
        )
        for file_id in upload_files:
            request = KnowledgeCleanseRequest(
                knowledge_id=1,
                file_id=file_id,
                file_version=0,
                source=source,
                filename="source.txt",
                idempotency_key="cleanse",
            )
            state = clean_policy.submit(request, context=context())
            handle = clean_policy.claim(
                "parser", job_id=state.job_id, lease_seconds=30, context=context()
            )
            assert clean_policy.begin_execution(handle, context=context())
            assert clean_policy.transition(
                handle, status="completed", artifact=artifact, context=context()
            )
        stores.legacy.index(
            index="kb-worker",
            id="legacy-sentinel",
            document={"content": "legacy remains"},
            refresh="wait_for",
        )
        calls, searches, probe_adapters = [], [], []

        def load_record(model_id, tenant_id):
            assert model_id in {2, 3} and tenant_id == "tenant-a"
            return {
                "tenant_id": tenant_id,
                "delete_flag": "N",
                "model_type": "embedding" if model_id == 2 else "rerank",
                "max_tokens": 2,
                "update_time": "v1",
            }

        class Adapter:
            def __init__(self, modality):
                self.modality = modality

            async def invoke(self, request):
                if self.modality == "probe":
                    return [[1.0, 0.5] for _ in request.inputs]
                if self.modality == "rerank":
                    searches.append("rerank")
                    assert request.documents == [content.decode()]
                    return [{"index": 0, "relevance_score": 0.98}]
                if request.inputs == ["worker"]:
                    searches.append("embedding")
                    return [[1.0, 0.5]]
                calls.append(request.inputs)
                if len(calls) == 2:
                    with engine.begin() as connection:
                        connection.execute(
                            UserTenant.__table__.update().values(delete_flag="Y")
                        )
                return [[1.0, 0.5] for _ in request.inputs]

        def build_adapter(record, modality, slot, tenant_id):
            assert modality == slot and modality in {"embedding", "rerank"} and tenant_id == "tenant-a"
            if modality == "embedding" and probe_adapters:
                return probe_adapters.pop(0)
            return Adapter(modality)

        def load_scoped_record(model_id, actor, *, context):
            context.remaining()
            return load_record(model_id, actor.tenant_id)

        models = ModelService(load_scoped_record, build_adapter, list_records=read_model_metadata)
        app = FastAPI(root_path="/api")
        app.include_router(create_knowledge_authorization_router())
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        listener.setblocking(False)
        rpc = AgentOSClient(
            "http://127.0.0.1:" + str(listener.getsockname()[1]),
            lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs),
        )
        api = KnowledgeService(rpc, models)
        worker = KnowledgeUploadWorker(
            rpc, models, max_artifact_bytes=1024 * 1024, max_source_bytes=1024 * 1024
        )
        workers = {"upload": worker, "delete": KnowledgeDeleteWorker(rpc)}
        actor = ServicePrincipal("user-a", "tenant-a")

        async def scenario():
            manager = ThreadManager(
                service_name="kb-worker-proof",
                lane_policies={
                    "model-embedding": LanePolicy(name="model-embedding", max_workers=1, max_queue_size=2,
                                                  queue_timeout_seconds=0, cancel_grace_seconds=2, shutdown_grace_seconds=5),
                    "model-tool-io": LanePolicy(name="model-tool-io", max_workers=2, max_queue_size=2,
                                                   queue_timeout_seconds=0, cancel_grace_seconds=2, shutdown_grace_seconds=5),
                    "data-process": LanePolicy("data-process", 4, 16, queue_timeout_seconds=5),
                    "control-io": LanePolicy(
                        name="control-io",
                        max_workers=4,
                        max_queue_size=8,
                        queue_timeout_seconds=0,
                        cancel_grace_seconds=2,
                        shutdown_grace_seconds=5,
                    ),
                },
            )
            manager.start()
            set_default_thread_manager(manager)
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    log_config=None,
                    access_log=False,
                    lifespan="off",
                    timeout_graceful_shutdown=3,
                )
            )
            server.capture_signals = lambda: nullcontext()
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            health_app = FastAPI(root_path="/api", lifespan=lambda app: knowledge_lifespan(app, workers=workers))
            health_app.add_middleware(AgentOSMiddleware)
            health_app.include_router(create_knowledge_router(api))
            health_app.include_router(create_model_router(models))
            health_app.include_router(create_tool_router(manager))
            # The model execution boundary is controlled; authorization and all storage remain real.
            prepared_knowledge.get_model_by_model_id = load_record
            prepared_knowledge.default_service = lambda: api
            install_health_contract(health_app)
            health_socket = socket.socket()
            health_socket.bind(("127.0.0.1", 0))
            health_socket.listen(128)
            health_socket.setblocking(False)
            health_url = "http://127.0.0.1:" + str(health_socket.getsockname()[1])
            public = AgentOSClient(health_url, lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs))
            health_server = uvicorn.Server(uvicorn.Config(
                health_app, log_config=None, access_log=False, lifespan="on",
                timeout_graceful_shutdown=3,
            ))
            health_server.capture_signals = lambda: nullcontext()
            health_serving = asyncio.create_task(health_server.serve(sockets=[health_socket]))

            async def db(action, *args, **kwargs):
                return await manager.run(
                    "control-io",
                    ManagedTaskSpec(task_name="worker-observation", owner="test"),
                    action,
                    *args,
                    **kwargs,
                )

            try:
                async with asyncio.timeout(10):
                    while not server.started or not health_server.started:
                        if serving.done():
                            await serving
                        if health_serving.done():
                            await health_serving
                        await asyncio.sleep(0.01)
                async with httpx.AsyncClient(trust_env=False) as health:
                    assert (await health.get(health_url + "/health/ready")).status_code == 200
                request = KnowledgeFileUpload(
                    knowledge_id=1,
                    file_id="a" * 32,
                    file_version=0,
                    artifact=artifact,
                    parser_version="v2",
                    idempotency_key="upload",
                    embedding_model={"model_id": 2, "revision": "v1"},
                    chunking_strategy="none",
                )
                admitted = await api.upload(request, actor)
                async with asyncio.timeout(15):
                    while True:
                        completed = await api.inspect(lookup(admitted), actor)
                        if completed.status == "completed":
                            break
                        task, = health_app.state.required_background_tasks
                        if task.done():
                            raise task.exception() or AssertionError("Dispatch stopped")
                        await asyncio.sleep(0.02)
                assert completed.status == "completed"
                assert (
                    await worker.process(lookup(admitted), actor, owner_id="worker-two")
                    == completed
                )
                assert calls == [[content.decode()]]
                row = await db(records.get, JOBS, admitted.job_id, context=context())
                policy = KnowledgeJobs(records, authorize=lambda *args, **kwargs: None)
                assert await db(
                    policy.is_visible,
                    lookup(admitted),
                    row["attempt_id"],
                    context=context(),
                )
                vectors = bind_knowledge_vectors(actor, "kb-worker", 2)
                owned.append(vectors)
                assert (
                    await db(vectors.count, "kb-worker", None, context=context()) == 1
                )
                vector = await db(
                    vectors.get,
                    VectorKey("kb-worker", "1/" + request.file_id + "/0/0"),
                    context=context(),
                )
                assert vector.generation == Revision(row["attempt_id"])
                assert vector.payload["content"] == content.decode()
                assert vector.payload["embedding_revision"] == "v1"
                if dispatch_only:
                    with socket.socket() as refused:
                        # A bound socket without a listener refuses connections without racing for a free port.
                        refused.bind(("127.0.0.1", 0))
                        provider = OpenAICompatibleEmbeddingAdapter(EmbeddingContext(
                            model_name="probe", base_url=f"http://127.0.0.1:{refused.getsockname()[1]}/v1",
                            api_key="synthetic", modality="embedding", factory="openai",
                        ))
                        with provider._session:
                            probe_adapters.extend((provider, Adapter("probe")))
                            pending = [
                                await public.upload_knowledge_file(
                                    request.model_copy(update={"file_id": char * 32}),
                                    actor.user_id, actor.tenant_id,
                                )
                                for char in "de"
                            ]
                            for job, expected in zip(pending, ("failed", "completed")):
                                async with asyncio.timeout(15):
                                    while True:
                                        polled = await public.inspect_knowledge_file(lookup(job), actor.user_id, actor.tenant_id)
                                        if polled.status not in {"queued", "running"}:
                                            assert polled.status == expected
                                            break
                                        await asyncio.sleep(0.03)
                        bad_row = await db(records.get, JOBS, pending[0].job_id, context=context())
                        assert bad_row["writer_ended"] and not bad_row["reconcile_required"]
                    assert await public.runtime_ready()
                    evidence["provider_refusal_isolated"] = True

                    task, = health_app.state.required_background_tasks
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    assert not await public.runtime_ready()
                    stopped_upload = request.model_copy(update={"idempotency_key": "stopped-dispatch"})
                    try:
                        await public.upload_knowledge_file(stopped_upload, actor.user_id, actor.tenant_id)
                    except RuntimeUpstreamError as error:
                        assert error.status_code == 503
                        assert json.loads(error.content) == {"code": KNOWLEDGE_UPLOAD_DISPATCH_UNAVAILABLE}
                    else:
                        raise AssertionError("Stopped worker accepted a new upload")
                    stopped_id = knowledge_job_id(stopped_upload, actor.tenant_id, actor.user_id)
                    assert await db(records.get, JOBS, stopped_id, context=context()) is None
                    evidence["stopped_upload_rejected"] = True
                    return

                evidence.update(await prove_search(public, actor, request, content.decode(), searches))
                search_service = KnowledgeSearchService(rpc, models)
                from agentos.knowledge.protocol import KnowledgeSearchAuthorization
                grant = await rpc.authorize_knowledge_search(
                    KnowledgeSearchAuthorization(knowledge_ids=[1]), actor.user_id, actor.tenant_id)
                bindings = [(grant.knowledge_bases[0], request.embedding_model)]
                bound = KnowledgeToolSearch(search_service, actor, bindings, file_refs=[KnowledgeFileReference(knowledge_id=1, file_id=request.file_id, file_version=0)])
                hits = await bound.search("worker", ["kb-worker"], search_mode="accurate")
                assert len(hits) == 1 and hits[0].file_id == request.file_id
                assert hits[0].content == content.decode() and hits[0].file_version == 0
                denied = KnowledgeToolSearch(search_service, actor, bindings, file_refs=[])
                assert await denied.search("worker", ["kb-worker"]) == []
                evidence["bound_tool_search"] = True
                refs = await db(resolve_tool_files, resources, actor.user_id, [1], [source.key], context=context())
                assert {ref.file_id for ref in refs} == set(upload_files)
                assert all(ref.knowledge_id == 1 and ref.file_version == 0 for ref in refs)
                resolved_tool = KnowledgeToolSearch(search_service, actor, bindings, file_refs=refs)
                selected_hits = await resolved_tool.search("worker", ["kb-worker"], search_mode="accurate")
                assert len(selected_hits) == 1 and selected_hits[0].file_id == request.file_id
                from nexent.core.agents.contracts.config import ToolConfig
                from nexent.core.agents.resources.tools import ToolResources
                from nexent.core.utils.observer import ProcessType
                captured = []
                tool_resources = ToolResources()
                tool_resources.observer = SimpleNamespace(add_message=lambda *event: captured.append(event))
                from runtime.knowledge_base.tools.search_tool import KnowledgeBaseSearchTool

                tool_config = ToolConfig(
                    class_name="KnowledgeBaseSearchTool", name="knowledge_base_search", source="local",
                    params={"index_names": ["kb-worker"], "search_mode": "accurate", "top_k": 3},
                    metadata={"knowledge_searcher": RuntimeKnowledgeTool(resolved_tool),
                              "allowed_index_names": ["kb-worker"]},
                )
                tool_config._knowledge_tool_class = KnowledgeBaseSearchTool
                sdk = tool_resources.create_local_tool(tool_config)
                rendered = await db(sdk.forward, "worker")
                assert content.decode() in rendered and not hasattr(sdk, "vdb_core") and not hasattr(sdk, "embedding_model")
                event, = [event for event in captured if event[1] == ProcessType.SEARCH_CONTENT]
                reference, = json.loads(event[2])
                assert reference["file_ref"] == {"knowledge_id": 1, "file_id": request.file_id, "file_version": 0}
                assert reference["cite_index"] == 1 and reference["url"] == ""
                evidence["sdk_standard_search"] = True
                from agentos.protocol import (
                    AgentToolInvocation,
                    KnowledgeSearchBinding,
                    ModelListQuery,
                    ToolBinding,
                )
                catalog = await public.list_models(ModelListQuery(model_type="embedding"), actor.user_id, actor.tenant_id)
                assert [entry.model_id for entry in catalog.models] == [2]
                assert "catalog-must-not-return-this-secret" not in catalog.model_dump_json()
                other_catalog = await public.list_models(ModelListQuery(model_type="rerank"), actor.user_id, "tenant-b")
                assert other_catalog.models == []
                evidence["model_metadata_catalog"] = True
                descriptor = KnowledgeSearchBinding(description={}, index_names=["kb-worker"],
                    allowed=[{"knowledge_id": 1, "index_name": "kb-worker", "revision": grant.knowledge_bases[0].revision}],
                    display_name_to_index={}, file_refs=refs, embedding_models={"kb-worker": request.embedding_model.model_dump()},
                    search_mode="accurate")
                trial = await public.invoke_tool(AgentToolInvocation(run_id="c" * 32,
                    tool=ToolBinding(tool_id="knowledge_base_search", version="2", parameters=descriptor.model_dump(mode="json")),
                    inputs={"query": "worker"}), actor.user_id, actor.tenant_id)
                assert content.decode() in trial.result
                evidence["knowledge_trial_agentos"] = True
                content_request, image_ref, image_bytes = await db(prepare_content, engine, source, clean_policy, actor, context)
                evidence.update(await prove_content(rpc, actor, content_request, image_ref, image_bytes, content, context))

                assert await db(resolve_tool_files, resources, actor.user_id, [1], ["unknown"], context=context()) == []
                from nexent.storage.errors import ScopeDenied
                try:
                    await db(resolve_tool_files, resources, "unknown-user", [1], [source.key], context=context())
                    raise AssertionError("Unknown actor cannot resolve document paths")
                except ScopeDenied:
                    pass
                evidence["authorized_tool_files"] = True
                # Model a Management deletion reservation after source-only cleanup.
                with engine.begin() as connection:
                    file_table = KnowledgeFileLifecycle.__table__
                    deletion = KnowledgeDeletionIntent(
                        knowledge_id=request.knowledge_id, file_id=request.file_id,
                        file_version=request.file_version, user_id=actor.user_id,
                        index_name="kb-worker", filename="source.txt", scope="full",
                    )
                    connection.execute(file_table.update().where(
                        file_table.c.file_id == request.file_id,
                    ).values(
                        status="DELETE_REQUESTED", stage="DELETE_ACCEPTED",
                        source_space=None, source_key=None, source_revision=None, source_sha256=None,
                        deletion_request=deletion.model_dump(mode="json"),
                    ))
                evidence.update(await prove_deletion(
                    api, actor, request, vectors, vector, workers, db, owned, calls,
                ))
                evidence.update(await prove_deleted_search(public, actor, request, searches))
                rejected = await api.upload(
                    request.model_copy(update={"file_id": "b" * 32}), actor
                )
                task, = health_app.state.required_background_tasks
                async with asyncio.timeout(15):
                    while True:
                        if task.done():
                            await task
                            raise AssertionError("Dispatch stopped after file authorization was revoked")
                        failed = await db(records.get, JOBS, rejected.job_id, context=context())
                        if failed["status"] == "failed":
                            break
                        await asyncio.sleep(0.02)
                async with httpx.AsyncClient(trust_env=False) as health:
                    assert (await health.get(health_url + "/health/ready")).status_code == 200
                    assert (await health.get(health_url + "/health/live")).status_code == 200
                assert (
                    failed["status"] == "failed"
                    and failed["writer_ended"]
                    and not failed["reconcile_required"]
                )
                assert not await db(
                    policy.is_visible,
                    lookup(rejected),
                    failed["attempt_id"],
                    context=context(),
                )
                assert (
                    await db(
                        vectors.count,
                        "kb-worker",
                        Comparison("file_id", "eq", "b" * 32),
                        context=context(),
                    )
                    == 0
                )
                assert len(calls) == 2
                evidence.update(
                    pinned_objects=True,
                    visible_generation=True,
                    duplicate_no_invoke=True,
                    revocation_before_write=True,
                    lifespan_discovery=True,
                    ready_after_revocation=True,
                )
            finally:
                try:
                    server.should_exit = True
                    health_server.should_exit = True
                    await asyncio.wait_for(asyncio.gather(serving, health_serving), timeout=5)
                finally:
                    health_socket.close()
                    drained = await manager.shutdown(timeout=5)
                    clear_default_thread_manager(manager)
                    assert not drained.stuck_execution_ids

        asyncio.run(scenario())
        assert (
            stores.legacy.get(index="kb-worker", id="legacy-sentinel")["_source"][
                "content"
            ]
            == "legacy remains"
        )
        evidence.update(
            legacy_preserved=True,
            dependency_images=stores.images,
            source_hashes={
                path: hashlib.sha256((root / path).read_bytes()).hexdigest()
                for path in (
                    "backend/runtime/knowledge_base/ingestion/worker.py",
                    "backend/runtime/knowledge_base/search.py",
                    "backend/runtime/knowledge_base/content.py",
                    "backend/management/services/knowledge_base/content_authorization.py",
                    "infrastructure/storage/knowledge/content.py",
                    "backend/management/services/knowledge_base/search_authorization.py",
                    "backend/management/services/knowledge_base/file/authorization.py",
                    "backend/agentos/knowledge/protocol.py",
                    "backend/runtime/agentos/routers/knowledge.py",
                    "backend/management/api/knowledge_base/agentos_authorization.py",
                    "web/agentos_client.py",
                    "backend/runtime/knowledge_base/ingestion/dispatch.py",
                    "backend/runtime/knowledge_base/files/deletion.py",
                    "backend/runtime/knowledge_base/jobs.py",
                    "backend/runtime/knowledge_base/ingestion/text.py",
                    "backend/runtime/api/application.py",
                    "infrastructure/storage/knowledge/cleanse.py",
                    "infrastructure/object_storage/knowledge.py",
                    "infrastructure/vdb/knowledge_layout.py",
                    "backend/runtime/knowledge_base/ports/resources.py",
                    "infrastructure/rdb/knowledge_dispatch.py",
                    "infrastructure/rdb/cleanse_resources.py",
                    "infrastructure/vdb/vector_schema.py",
                    "infrastructure/vdb/vector_store.py",
                )
            },
        )
    finally:
        if listener is not None:
            listener.close()
        for port in owned:
            port.close()
        stores.close()
    evidence["owned_cleanup"] = True
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1], dispatch_only="--dispatch-only" in sys.argv[2:])
