# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prove hosted REST and SSE contracts against an isolated transactional database."""

import hashlib
import io
import json
import secrets
import subprocess
import tarfile
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from contracts.constants import environment
from contracts.hosted_agent import HostedHealthObservation, HostedHealthResult
from fastapi import FastAPI
from fastapi.testclient import TestClient
from management.api.agent import hosted
from management.services.agent.hosted import catalog, operations
from sqlalchemy import create_engine, insert, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from infrastructure.rdb import client as database
from infrastructure.rdb.account_record import RolePermission, UserAccount, UserTenant
from infrastructure.rdb.agent_record import AgentInfo, AgentVersion
from infrastructure.rdb.hosted_agent_access import HostedImage, HostedOperation

pytestmark = [pytest.mark.case_id("AGENT-HOSTED-UPLOAD-D2-001"), pytest.mark.stage("D2")]
OWNER = {"Authorization": "owner"}
FOREIGN = {"Authorization": "foreign"}


def docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise AssertionError(f"Isolated PostgreSQL {args[0]} failed")
    return result.stdout.strip()


@pytest.fixture(scope="module")
def engine():
    name = "nexent-hosted-d2-" + uuid4().hex
    password = secrets.token_hex(24)
    docker("run", "--pull=never", "--name", name, "-d", "-p", "127.0.0.1::5432",
           "-e", f"POSTGRES_PASSWORD={password}", "postgres:15-alpine")
    engine = None
    try:
        port = int(docker("port", name, "5432/tcp").rsplit(":", 1)[1])
        engine = create_engine(f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres")
        for _ in range(120):
            try:
                with engine.begin() as connection:
                    connection.execute(text("CREATE SCHEMA nexent"))
                break
            except OperationalError:
                time.sleep(0.2)
        else:
            pytest.fail("Isolated PostgreSQL did not become ready")
        for table in (AgentInfo, AgentVersion, HostedImage, HostedOperation, UserAccount, UserTenant, RolePermission):
            table.__table__.create(engine)
        with engine.begin() as db:
            db.execute(insert(RolePermission).values(user_role="DEV", permission_category="RESOURCE",
                                                     permission_type="AGENT", permission_subtype="CREATE"))
            for principal in ("owner", "foreign"):
                db.execute(insert(UserAccount).values(user_id=principal, user_roles=["DEV"]))
                db.execute(insert(UserTenant).values(user_id=principal, tenant_id=principal))
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        docker("rm", "-fv", name)


def docker_archive(layer=b"hosted-layer"):
    config = {"os": "linux", "architecture": "amd64", "config": {"Labels": {"io.nexent.hosted.contract": "v1"}},
              "rootfs": {"type": "layers", "diff_ids": ["sha256:" + hashlib.sha256(layer).hexdigest()]}}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as output:
        entries = {"manifest.json": json.dumps([{"Config": "config.json", "Layers": ["layer.tar"]}]).encode(),
                   "config.json": json.dumps(config).encode(), "layer.tar": layer}
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            output.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def fixture(monkeypatch, engine):
    from permissions import rbac

    monkeypatch.setattr(rbac, "_INITIALIZED", False)
    monkeypatch.setattr(rbac, "_ROLE_PERMISSIONS", {})
    size = len(docker_archive())
    monkeypatch.setattr(environment, "HOSTED_AGENT_UPLOAD_BYTES", size)
    monkeypatch.setattr(environment, "HOSTED_AGENT_TENANT_BYTES", size * 8)
    monkeypatch.setattr(environment, "HOSTED_AGENTS_ENABLED", True)
    monkeypatch.setattr(environment, "HOSTED_AGENT_PUBLISHER_TENANTS", {"owner", "foreign"})
    monkeypatch.setattr(environment, "HOSTED_AGENT_ARCHITECTURE", "amd64")
    monkeypatch.setattr(database.db_client, "session_maker", sessionmaker(bind=engine))
    monkeypatch.setattr(hosted, "get_current_user_id", lambda token: (token, token))
    objects = {}

    def store(path, key):
        objects[key] = Path(path).read_bytes()
        return True, key

    monkeypatch.setattr(catalog, "hosted_image_store", lambda: SimpleNamespace(upload_file=store))

    async def local_io(name, fn, *args, lane=None):
        return fn(*args)

    monkeypatch.setattr(hosted, "blocking", local_io)
    monkeypatch.setattr(operations, "blocking", local_io)

    class ControlledRuntime:
        def __init__(self):
            self.receipts = {}
            self.fail_next_candidate = False

        async def hosted_health(self, query, user, tenant):
            assert user == tenant == "owner"
            return HostedHealthResult(items={
                deployment_id: HostedHealthObservation(health="ready", checked_at="2026-12-11T09:00:00Z",
                                                       verified_contract_version="v1", session_count=0)
                for deployment_id in query.deployment_ids
            })

        async def hosted_operation(self, payload, user, tenant):
            assert user == tenant == "owner"
            if payload.action == "test_events":
                assert self.receipts[payload.operation_id] == "test"
                return {"status": "succeeded", "events": [{"seq": 1, "type": "answer", "content": "sample answer"}]}
            assert payload.operation_id not in self.receipts
            self.receipts[payload.operation_id] = payload.action
            if self.fail_next_candidate and payload.action == "prepare":
                self.fail_next_candidate = False
                return {"status": "failed"}
            return {"status": "succeeded"}

    remote = ControlledRuntime()
    monkeypatch.setattr(operations, "client", lambda: remote)
    app = FastAPI()
    app.add_exception_handler(catalog.HostedError, hosted.hosted_error_handler)
    app.include_router(hosted.router, prefix="/api")
    with TestClient(app) as http:
        draft = http.post("/api/agent/hosted_drafts", headers=OWNER, json={"name": "sample_" + uuid4().hex})
        assert draft.status_code == 201, draft.text
        base = f"/api/agent/{draft.json()['agent_id']}"
        yield http, base, remote, objects


def reserve(http, base, size):
    response = http.post(base + "/image_uploads", headers=OWNER, json={"filename": "test.tar", "size_bytes": size})
    assert response.status_code == 201, response.text
    return base + "/image_uploads/" + response.json()["upload_id"]


def test_private_bounded_upload(fixture):
    http, base, remote, objects = fixture
    data = docker_archive()
    url = reserve(http, base, len(data))
    assert http.put(url + "/content", headers=FOREIGN, content=data).status_code == 404
    assert http.get(url, headers=FOREIGN).status_code == 404
    too_large = http.post(base + "/image_uploads", headers=OWNER,
                          json={"filename": "large.tar", "size_bytes": len(data) + 1})
    assert too_large.status_code == 413
    assert http.put(url + "/content", headers=OWNER, content=data + b"x").status_code == 413
    assert http.put(url + "/content", headers=OWNER, content=b"x" * len(data)).status_code == 422
    assert http.get(url, headers=OWNER).json()["artifact_id"] is None
    assert not objects
    result = http.put(url + "/content", headers=OWNER, content=data)
    assert result.status_code == 200 and result.json()["status"] == "ready"
    assert result.json()["archive_sha256"] == hashlib.sha256(data).hexdigest()
    assert len(objects) == 1 and not remote.receipts
    assert http.put(url + "/content", headers=OWNER, content=b"x" * len(data)).status_code == 409


def test_idempotent_publication_and_private_test(fixture):
    http, base, remote, objects = fixture
    data = docker_archive()
    upload = reserve(http, base, len(data))
    artifact_id = http.put(upload + "/content", content=data, headers=OWNER).json()["artifact_id"]
    config = http.put(base + "/hosted_config", headers=OWNER, json={"draft_revision": 1, "artifact_id": artifact_id})
    assert config.status_code == 200, config.text
    revision = config.json()["draft_revision"]

    def post(action, key, revision, **extra):
        return http.post(base + "/hosted_operations", headers={**OWNER, "Idempotency-Key": key},
                         json={"action": action, "draft_revision": revision, **extra})

    def finish(receipt):
        import asyncio
        op_id, attempt, user, tenant, payload = operations._claim()
        assert op_id == receipt
        result = asyncio.run(remote.hosted_operation(payload, user, tenant))
        operations._settle(op_id, attempt, result)
        return http.get(base + "/hosted_operations/" + op_id, headers=OWNER).json()

    test_run = post("test", "test", revision, prompt="Check the fixture").json()["test_run_id"]
    assert finish(test_run)["status"] == "succeeded"
    events = base + "/hosted_test_runs/" + test_run + "/events"
    assert http.get(events, headers=FOREIGN).status_code == 404
    assert "sample answer" in http.get(events, headers=OWNER).text
    first = post("publish", "publish-v1", revision)
    assert first.status_code == 202
    duplicate = post("publish", "publish-v1", revision)
    assert duplicate.json()["operation_id"] == first.json()["operation_id"]
    assert finish(first.json()["operation_id"])["version_no"] == 1
    assert list(remote.receipts.values()) == ["test", "prepare"]
    assert post("publish", "publish-v1", revision + 1).status_code == 409
    assert post("publish", "stale", revision).status_code == 409
    remote.fail_next_candidate = True
    failed = post("publish", "publish-v2", revision + 1)
    assert finish(failed.json()["operation_id"])["status"] == "failed"
    assert http.get(base + "/hosted_config", headers=OWNER).json()["current_version_no"] == 1
    versions = http.get(base + "/hosted_deployments", headers=OWNER).json()["items"]
    assert [(item["version_no"], item["health"], item["verified_contract_version"]) for item in versions] == [(1, "ready", "v1")]
    assert len(objects) == 1


def test_archive_retains_history_and_rejects_active_or_foreign(fixture, monkeypatch, engine):
    from fastapi import Request
    from runtime.api import hosted_session
    from sqlalchemy import insert, select, update

    from infrastructure.agentos_identity import ServicePrincipal
    from infrastructure.rdb.agent_execution import AgentExecution
    from infrastructure.rdb.conversation_record import (
        ConversationMessage,
        ConversationRecord,
    )
    from infrastructure.rdb.hosted_runtime import (
        HostedSession,
        live_deployment_reference,
        read_pin,
    )

    _, base, _, _ = fixture
    agent_id = int(base.rsplit("/", 1)[1])
    for model in (ConversationRecord, ConversationMessage, HostedSession, AgentExecution):
        model.__table__.create(engine, checkfirst=True)
    with engine.begin() as db:
        convo = db.scalar(insert(ConversationRecord).values(agent_id=agent_id, conversation_title="keep", created_by="owner")
                          .returning(ConversationRecord.conversation_id))
        db.execute(insert(ConversationMessage).values(conversation_id=convo, message_index=1,
                                                       message_role="assistant", message_content="retained answer"))
        deployment = uuid4().hex
        db.execute(insert(HostedSession).values(conversation_id=convo, tenant_id="owner", created_by="owner", agent_id=agent_id,
                                               version_no=1, deployment_id=deployment, context_id=uuid4().hex,
                                               pending_message_id=uuid4().hex))

    # The Gateway signature transport is replaced by one already-verified actor per request.
    from contextvars import ContextVar
    identity = ContextVar("hosted_case_identity")
    app = FastAPI()

    @app.middleware("http")
    async def inject_scope(request: Request, call_next):
        principal = request.headers["authorization"]
        token = identity.set({"kind": "session", "tenant_id": principal, "user_id": principal})
        try:
            return await call_next(request)
        finally:
            identity.reset(token)

    async def io_adapter(name, fn, *args, lane, owner, **kwargs):
        return fn(*args, **kwargs)
    monkeypatch.setattr(hosted_session, "trusted_identity", identity.get)
    monkeypatch.setattr(hosted_session, "run_blocking", io_adapter)
    app.include_router(hosted_session.router, prefix="/api")
    url = f"{base}/hosted_sessions/{convo}"
    with TestClient(app) as client:
        assert client.get(url, headers=FOREIGN).status_code == 404
        assert client.post(url + "/archive", headers=FOREIGN).status_code == 404
        assert client.get(url, headers=OWNER).json()["status"] == "active"
        assert client.post(url + "/archive", headers=OWNER).status_code == 409
        assert live_deployment_reference("owner", deployment)
        with engine.begin() as db:
            db.execute(update(HostedSession).where(HostedSession.conversation_id == convo).values(pending_message_id=None))
        for _ in range(2):
            assert client.post(url + "/archive", headers=OWNER).json() == {"conversation_id": convo, "status": "archived"}
        assert client.get(url, headers=OWNER).json()["status"] == "archived"
        assert not live_deployment_reference("owner", deployment)
        with pytest.raises(PermissionError):
            read_pin(convo, ServicePrincipal("owner", "owner"))
        with engine.begin() as db:
            assert db.scalar(select(ConversationMessage.message_content).where(ConversationMessage.conversation_id == convo,
                                                                              ConversationMessage.delete_flag == "N")) == "retained answer"


def test_cache_reclamation_waits_for_last_sealed_archive(fixture, monkeypatch, engine):
    from management.services.agent.hosted import retention
    from sqlalchemy import select, update

    http, base, _, objects = fixture
    data = docker_archive(b"test-cache-reclamation")
    artifacts = []
    for _ in range(2):
        upload = reserve(http, base, len(data))
        artifacts.append(http.put(upload + "/content", content=data, headers=OWNER).json()["artifact_id"])
    assert http.put(base + "/hosted_config", headers=OWNER,
                    json={"draft_revision": 1, "artifact_id": artifacts[1]}).status_code == 200
    assert http.post(base + "/hosted_operations", headers={**OWNER, "Idempotency-Key": "internal-only"},
                     json={"action": "reclaim_image", "draft_revision": 2}).status_code == 422

    def remove(key):
        objects.pop(key)
        return True, key

    monkeypatch.setattr(retention, "hosted_image_store", lambda: SimpleNamespace(delete_file=remove))
    expired = catalog.utc_now() - timedelta(seconds=environment.HOSTED_AGENT_RETENTION_SECONDS + 10)
    with engine.begin() as db:
        db.execute(update(HostedImage).where(HostedImage.artifact_id.in_(artifacts)).values(update_time=expired))
    retention.collect_unused_image()
    retention.collect_unused_image()
    assert len(objects) == 1 and operations._claim() is None
    with engine.begin() as db:
        assert db.scalar(select(HostedImage.delete_flag).where(HostedImage.artifact_id == artifacts[0])) == "Y"
        assert db.scalar(select(HostedImage.delete_flag).where(HostedImage.artifact_id == artifacts[1])) == "N"
    assert http.put(base + "/hosted_config", headers=OWNER, json={"draft_revision": 2}).status_code == 200
    with engine.begin() as db:
        db.execute(update(HostedImage).where(HostedImage.artifact_id == artifacts[1]).values(update_time=expired))
    retention.collect_unused_image()
    assert not objects
    op_id, attempt, actor, tenant, cmd = operations._claim()
    assert (cmd.action, cmd.deployment.artifact_id, actor, tenant) == ("reclaim_image", artifacts[1], "hosted-retention", "owner")
    operations._settle(op_id, attempt, {"status": "failed"})
    with engine.begin() as db:
        db.execute(update(HostedOperation).where(HostedOperation.operation_id == op_id).values(retry_at=expired))
    retried, attempt, _, _, retry_cmd = operations._claim()
    assert retried == op_id and retry_cmd.operation_id != cmd.operation_id and retry_cmd.deployment == cmd.deployment
    operations._settle(op_id, attempt, {"status": "succeeded"})
    with engine.begin() as db:
        assert db.scalar(select(HostedOperation.status).where(HostedOperation.operation_id == op_id)) == "succeeded"
    assert http.get(base + "/hosted_operations/" + op_id, headers=OWNER).status_code == 404
