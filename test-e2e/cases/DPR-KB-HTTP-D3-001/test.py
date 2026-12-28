# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Actual bidirectional AgentOS HTTP and PostgreSQL with owned test resources."""

import asyncio
import hashlib
import json
import socket
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.stage("D3")
@pytest.mark.case_id("DPR-KB-HTTP-D3-001")
def test_signed_knowledge_lifecycle(record_property, monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[3]
    sys.path[:0] = [
        str(root),
        str(root / "backend"),
        str(root / "sdk"),
        str(Path(__file__).parent),
    ]
    import httpx
    import sqlalchemy as sa
    import uvicorn
    from agentos.knowledge.protocol import (
        KnowledgeFileDelete,
        KnowledgeFileUpload,
        KnowledgeJobLookup,
        KnowledgeOperation,
        ObjectReference,
    )
    from contracts.constants import environment
    from agentos.errors import RuntimeUpstreamError
    from contracts.knowledge.cleanse import KnowledgeCleanseRequest
    from contracts.knowledge.deletion import KnowledgeDeletionIntent
    from coordinator_probe import check_management_coordinator
    from fastapi import FastAPI
    from management.api.knowledge_base.agentos_authorization import (
        create_knowledge_authorization_router,
    )
    from management.services.file.cleanse.authorization import (
        KnowledgeCleanseAuthorization,
    )
    from management.services.file.cleanse.jobs import CleanseJobs
    from nexent.core.concurrency import (
        LanePolicy,
        ThreadManager,
        clear_default_thread_manager,
        set_default_thread_manager,
    )
    from nexent.storage.models import OperationContext, RecordQuery, StorageScope
    from public_probe import install_public_ingestion, observe_requests
    from runtime.agentos.routers.knowledge import create_knowledge_router
    from runtime.agentos.middleware import AgentOSMiddleware
    from runtime.agentos.routers.model import create_model_router
    from runtime.knowledge_base.admission import KnowledgeService
    from runtime.model.inference import ModelService
    from infrastructure.rdb.model_record import ModelRecord
    from infrastructure.rdb.model_invocation import read_invocation_model
    from infrastructure.rdb.agent_record import AgentInfo
    from infrastructure.rdb.tenant_config_record import TenantConfig
    from timeout_probe import check_lost_admission

    from web.agentos_client import AgentOSClient
    from agentos.identity import ServicePrincipal
    from permission.identity.agentos import sign_call
    from infrastructure.rdb.account_record import (
        RolePermission,
        TenantGroupInfo,
        TenantGroupUser,
        UserAccount,
        UserTenant,
    )
    from infrastructure.rdb.cleanse_jobs import DATASET, bind_cleanse_jobs, cleanse_jobs
    from infrastructure.rdb.cleanse_resources import TABLES, bind_cleanse_resources
    from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle
    from infrastructure.rdb.knowledge_jobs import FILES, JOBS, bind_knowledge_jobs, jobs
    from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
    from infrastructure.rdb.resource_grants import ResourceGrant

    def docker(*args):
        return subprocess.check_output(
            ["docker", *args], text=True, stderr=subprocess.PIPE, timeout=30
        ).strip()

    def context():
        return OperationContext("kb-http-" + uuid4().hex, time.monotonic() + 15)

    def lookup(state):
        return KnowledgeJobLookup(
            **state.model_dump(
                include={"knowledge_id", "file_id", "file_version", "job_id"}
            )
        )

    name = "dpr-kb-http-" + uuid4().hex
    container = engine = None
    ports = []
    sockets = []
    try:
        image_id = docker(
            "image", "inspect", "--format", "{{.Id}}", "postgres:15-alpine"
        )
        container = docker(
            "run",
            "--rm",
            "-d",
            "--name",
            name,
            "-e",
            "POSTGRES_PASSWORD=fixture-password",
            "-p",
            "127.0.0.1::5432",
            "postgres:15-alpine",
        )
        deadline = time.monotonic() + 50
        while True:
            ready = subprocess.run(
                ["docker", "exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
                capture_output=True,
                check=False,
                timeout=10,
            )
            if ready.returncode == 0:
                break
            assert time.monotonic() < deadline, (
                "Owned database startup exceeded deadline"
            )
            time.sleep(0.2)
        port = json.loads(docker("inspect", container))[0]["NetworkSettings"]["Ports"][
            "5432/tcp"
        ][0]["HostPort"]
        engine = sa.create_engine(
            f"postgresql+psycopg2://postgres:fixture-password@127.0.0.1:{port}/postgres",
            connect_args={"connect_timeout": 2},
            hide_parameters=True,
        )
        for key, value in {
            "POSTGRES_USER": "postgres",
            "NEXENT_POSTGRES_PASSWORD": "fixture-password",
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": port,
            "POSTGRES_DB": "postgres",
            "JWT_SECRET": "synthetic-kb-http-key",
        }.items():
            monkeypatch.setattr(environment, key, value)
        source = ObjectReference(
            space="files", key="source", version="etag:source", sha256="a" * 64
        )
        artifact = ObjectReference(
            space="files",
            key="artifacts/source/artifact.json",
            version="etag:artifact",
            sha256="b" * 64,
        )
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE SCHEMA nexent")
            for table in (
                UserTenant.__table__,
                TenantGroupInfo.__table__,
                TenantGroupUser.__table__,
                UserAccount.__table__,
                RolePermission.__table__,
                KnowledgeRecord.__table__,
                ResourceGrant.__table__,
                ModelRecord.__table__,
                TenantConfig.__table__,
                AgentInfo.__table__,
                KnowledgeFileLifecycle.__table__,
                cleanse_jobs,
            ):
                table.create(connection)
            connection.execute(RolePermission.__table__.insert(), [
                {"user_role": "DEV", "tenant_id": "tenant-a", "permission_category": "RESOURCE",
                 "permission_type": resource, "permission_subtype": action}
                for resource, action in (("kb", "view"), ("kb", "edit"), ("model", "use"))
            ])
            connection.execute(ModelRecord.__table__.insert().values(
                model_id=2, model_name="embed", model_type="embedding", tenant_id="tenant-a",
                update_time=sa.text("TIMESTAMP '2026-12-14 10:00:00'"), delete_flag="N",
            ))
            migrations = root / "deploy/sql/migrations"
            for name in (
                "v2.9.0_017_runtime_knowledge_jobs.sql",
                "v2.9.0_022_knowledge_progress_snapshot.sql",
                "v2.9.0_027_runtime_knowledge_base_deletion.sql",
                "v2.9.0_030_runtime_chunk_mutations.sql",
                "v2.9.0_031_runtime_collection_setup.sql",
                "v2.9.0_032_legacy_knowledge_file_identity.sql",
                "v2.9.0_033_activate_legacy_file_identity.sql",
                "v2.9.0_034_runtime_native_chunk_mutations.sql",
            ):
                connection.exec_driver_sql((migrations / name).read_text(encoding="utf-8"))
            _check_execution_ownership(connection, monkeypatch)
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
                    index_name="kb-one",
                    embedding_model_id=2,
                    tenant_id="tenant-a",
                    created_by="user-a",
                    delete_flag="N",
                )
            )
            connection.execute(
                KnowledgeFileLifecycle.__table__.insert().values(
                    file_id="a" * 32,
                    knowledge_id=1,
                    tenant_id="tenant-a",
                    index_name="kb-one",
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
        ports.extend((resources, clean_records, records))
        cleanse = CleanseJobs(
            clean_records,
            authorize=KnowledgeCleanseAuthorization(
                resources, user_id="user-a"
            ).authorize,
            parser_version="v2",
        )
        clean_request = KnowledgeCleanseRequest(
            knowledge_id=1,
            file_id="a" * 32,
            file_version=0,
            source=source,
            filename="source.txt",
            idempotency_key="cleanse",
        )
        clean_state = cleanse.submit(clean_request, context=context())
        clean_handle = cleanse.claim(
            "parser-proof",
            job_id=clean_state.job_id,
            lease_seconds=30,
            context=context(),
        )
        assert cleanse.begin_execution(clean_handle, context=context())
        assert cleanse.transition(
            clean_handle, status="completed", artifact=artifact, context=context()
        )

        model_loads = []

        def load_model(model_id, actor, *, context):
            context.remaining()
            model_loads.append((model_id, actor.tenant_id))
            assert model_id == 2 and actor.tenant_id == "tenant-a"
            return read_invocation_model(model_id, actor, context=context)

        def no_provider(*args, **kwargs):
            raise AssertionError("Admission must not invoke a model provider")

        for _ in range(2):
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen(128)
            listener.setblocking(False)
            sockets.append(listener)
        management_url, runtime_url = (
            "http://127.0.0.1:" + str(listener.getsockname()[1]) for listener in sockets
        )

        def client(**kwargs):
            return httpx.AsyncClient(trust_env=False, **kwargs)

        management_app = FastAPI(root_path="/api")
        management_app.include_router(create_knowledge_authorization_router())
        monkeypatch.setattr(environment, "RUNTIME_SERVICE_URL", runtime_url)
        monkeypatch.setattr(environment, "KNOWLEDGE_CLEANSE_PARSER_VERSION", "v2")
        install_public_ingestion(management_app, engine, monkeypatch, tmp_path)
        runtime_app = FastAPI(root_path="/api")
        runtime_requests = observe_requests(runtime_app)

        runtime_app.add_middleware(AgentOSMiddleware)
        runtime_app.include_router(
            create_model_router(ModelService(load_model, no_provider))
        )
        runtime_app.include_router(
            create_knowledge_router(
                KnowledgeService(
                    AgentOSClient(management_url, client),
                    ModelService(load_model, no_provider),
                )
            )
        )

        async def scenario():
            manager = ThreadManager(
                service_name="kb-http-proof",
                lane_policies={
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
            servers, tasks = [], []
            try:
                for app, listener in zip((management_app, runtime_app), sockets):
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
                    servers.append(server)
                    tasks.append(asyncio.create_task(server.serve(sockets=[listener])))
                async with asyncio.timeout(10):
                    while not all(server.started for server in servers):
                        for task in tasks:
                            if task.done():
                                await task
                        await asyncio.sleep(0.01)
                api = AgentOSClient(runtime_url, client)
                request = KnowledgeFileUpload(
                    knowledge_id=1,
                    file_id="a" * 32,
                    file_version=0,
                    artifact=artifact,
                    parser_version="v2",
                    idempotency_key="upload",
                    embedding_model={"model_id": 2, "revision": "2026-12-14T10:00:00"},
                )
                first = await api.upload_knowledge_file(request, "user-a", "tenant-a")
                assert first.status == "queued"
                assert (
                    await api.upload_knowledge_file(request, "user-a", "tenant-a")
                    == first
                )
                assert (
                    await api.inspect_knowledge_file(
                        lookup(first), "user-a", "tenant-a"
                    )
                    == first
                )
                body = request.model_dump_json().encode()
                token = sign_call(
                    KnowledgeOperation.UPLOAD,
                    body,
                    ServicePrincipal("user-a", "tenant-a"),
                )
                async with httpx.AsyncClient(trust_env=False, timeout=10) as raw:
                    denied = await raw.post(
                        runtime_url + "/api" + KnowledgeOperation.UPLOAD.value,
                        content=body + b" ",
                        headers={"Authorization": "Bearer " + token},
                    )
                    assert denied.status_code == 401
                for payload, tenant, expected in (
                    (request, "other", 403),
                    (
                        request.model_copy(
                            update={
                                "artifact": artifact.model_copy(
                                    update={"key": "unconfirmed"}
                                )
                            }
                        ),
                        "tenant-a",
                        403,
                    ),
                    (
                        request.model_copy(
                            update={
                                "embedding_model": request.embedding_model.model_copy(
                                    update={"revision": "wrong"}
                                )
                            }
                        ),
                        "tenant-a",
                        409,
                    ),
                ):
                    with pytest.raises(RuntimeUpstreamError) as error:
                        await api.upload_knowledge_file(payload, "user-a", tenant)
                    assert error.value.status_code == expected

                def count_jobs():
                    return records.count(JOBS, RecordQuery(), context=context())

                # The direct record assertion runs outside the ASGI event loop below.
                assert len(model_loads) == 3
                intent = KnowledgeDeletionIntent(
                    knowledge_id=1, file_id=request.file_id, file_version=0,
                    user_id="user-a", scope="full", index_name="kb-one",
                    filename="source.txt", source=source,
                )
                with engine.begin() as connection:
                    connection.execute(
                        KnowledgeFileLifecycle.__table__.update()
                        .where(KnowledgeFileLifecycle.__table__.c.file_id == request.file_id)
                        .values(status="DELETE_REQUESTED", deletion_request=intent.model_dump(mode="json"))
                    )
                delete = KnowledgeFileDelete(
                    knowledge_id=1,
                    file_id=request.file_id,
                    file_version=0,
                    idempotency_key="delete",
                )
                deleting = await api.delete_knowledge_file(delete, "user-a", "tenant-a")
                assert (
                    deleting.status == "cleanup_pending"
                    and not deleting.physical_cleanup_complete
                )
                assert (
                    await api.inspect_knowledge_file(
                        lookup(first), "user-a", "tenant-a"
                    )
                ).status == "cancelled"
                assert (
                    await api.inspect_knowledge_file(
                        lookup(deleting), "user-a", "tenant-a"
                    )
                ).status == "cleanup_pending"
                await check_lost_admission(api, engine, monkeypatch)
                with engine.connect() as connection:
                    assert (
                        connection.execute(
                            sa.select(sa.func.count()).select_from(jobs)
                        ).scalar_one()
                        == 3
                    )
                await check_management_coordinator(
                    api, engine, source, artifact, context, runtime_requests, management_url
                )
                with engine.begin() as connection:
                    connection.execute(
                        UserTenant.__table__.update().values(delete_flag="Y")
                    )
                with pytest.raises(RuntimeUpstreamError) as revoked:
                    await api.inspect_knowledge_file(
                        lookup(first), "user-a", "tenant-a"
                    )
                assert revoked.value.status_code == 403
                return count_jobs
            finally:
                try:
                    for server in servers:
                        server.should_exit = True
                    await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
                finally:
                    drained = await manager.shutdown(timeout=5)
                    clear_default_thread_manager(manager)
                    assert not drained.stuck_execution_ids

        count = asyncio.run(scenario())
        assert count() == 4
        record_property(
            "knowledge_http_probe",
            json.dumps(
                {
                    "signed_bidirectional_http": True,
                    "live_management_authorization": True,
                    "durable_runtime_jobs": True,
                    "provider_invoked": False,
                    "physical_cleanup_claimed": False,
                    "management_coordinator_lost_reply_inspect_only": True,
                    "dependency_image_id": image_id,
                    "source_hashes": {
                        path: hashlib.sha256((root / path).read_bytes()).hexdigest()
                        for path in (
                            "backend/runtime/knowledge_base/admission.py",
                            "backend/management/services/knowledge_base/authorization.py",
                            "web/agentos_client.py",
                            "backend/management/services/knowledge_base/ingestion/coordinator.py",
                        )
                    },
                },
                sort_keys=True,
            ),
        )
    finally:
        for listener in sockets:
            listener.close()
        for records in ports:
            records.close()
        if engine is not None:
            engine.dispose()
        remaining = docker("ps", "-aq", "--filter", "name=^/" + name + "$")
        if container is None and remaining:
            container = remaining
        if container is not None:
            docker("rm", "-f", "-v", container)
        assert not docker("ps", "-aq", "--filter", "name=^/" + name + "$")


def _check_execution_ownership(connection, monkeypatch):
    from contextlib import nullcontext
    import sqlalchemy as sa
    from sqlalchemy.orm import Session
    from infrastructure.rdb import agent_execution as ledger
    from infrastructure.rdb.tenant_config_record import TenantConfig

    checkpoint = connection.begin_nested()
    from contracts.errors.exceptions import AgentNotFoundError
    from infrastructure.rdb import agent_snapshot_records, automation_agent_identity, execution_models, model_bindings, model_records
    from infrastructure.rdb.agent_record import AgentInfo

    for number, key in enumerate(("PRIVATE_SETTING", "EMBEDDING_ID"), 1):
        connection.execute(TenantConfig.__table__.insert().values(
            tenant_config_id=number, tenant_id="tenant-a", config_key=key, config_value=str(number), delete_flag="N",
        ))
    connection.execute(AgentInfo.__table__.insert().values(
        agent_id=7, version_no=0, tenant_id="tenant-a", name="old", delete_flag="Y",
    ))
    ledger.AgentExecution.__table__.create(connection, checkfirst=True)
    with Session(bind=connection) as session, monkeypatch.context() as patch:
        for reader in (ledger, agent_snapshot_records, automation_agent_identity, execution_models, model_bindings, model_records):
            patch.setattr(reader, "get_db_session", lambda *_: nullcontext(session))
        assert model_bindings.get_bound_model("tenant-a", "embedding")["model_id"] == 2
        assert model_bindings.get_bound_model("tenant-b", "embedding") is None
        assert execution_models.get_model_by_model_id(2, "tenant-b") is None
        connection.exec_driver_sql("UPDATE nexent.model_record_t SET model_name='changed' WHERE model_id=2")
        assert execution_models.get_model_by_model_id(2, "tenant-a")["model_name"] == "changed"
        connection.exec_driver_sql("UPDATE nexent.model_record_t SET delete_flag='Y' WHERE model_id=2")
        assert model_bindings.get_bound_model("tenant-a", "embedding") is None
        with pytest.raises(AgentNotFoundError):
            agent_snapshot_records.search_agent_info_by_agent_id(7, "tenant-a")
        assert automation_agent_identity.bound_agent_deleted(7, "tenant-a")
        for index, (scope, resources, expired) in enumerate((
            ("nl2agent_main", {}, True), ("nl2skill_main", ledger.RUNTIME_CREATOR_RESOURCES, True),
            (None, {}, True), ("nl2skill_main", {}, False),
        ), 1):
            session.add(ledger.AgentExecution(
                run_id=str(index) * 32, tenant_id="tenant-a", created_by="owner", conversation_id=index,
                status="running", delete_flag="N", agent_scope=scope, resource_versions=resources,
                lease_until=sa.text("now() - interval '1 day'" if expired else "now() + interval '1 day'"),
            ))
        session.flush()
        assert ledger.recover_management_creators() == 1
        assert session.get(ledger.AgentExecution, "1" * 32).status == "failed"
        assert ledger.recover_expired_executions() == 2
        assert session.get(ledger.AgentExecution, "4" * 32).status == "running"
    checkpoint.rollback()
